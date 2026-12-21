from __future__ import annotations

import atexit
import io
import json
import os
import queue
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from enum import Enum, auto
from typing import IO, TextIO

from skillint._links import MARKDOWN_SUFFIXES
from skillint._model import SKILL_MD, Finding, Skill, SkillMdFenced, is_legal_root

_TIMEOUT_SECONDS = 30
_STOP_SECONDS = 1
_JOIN_SECONDS = 0.2
_CLEANUP_CWD = "--cleanup-cwd"
_MAX_WORKERS = 8
_BATCH_CHARS = 20_000


class _Phase(Enum):
    NOT_STARTED = auto()
    READY = auto()
    DEAD = auto()


@dataclass(frozen=True, slots=True)
class MarkdownHit:
    markdown_id: str
    finding: Finding


@dataclass(frozen=True, slots=True)
class MarkdownScan:
    hits: tuple[MarkdownHit, ...]
    failures: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Document:
    path: str
    text: str
    shift: int


@dataclass(frozen=True, slots=True)
class _Request:
    rules: tuple[str, ...]
    documents: tuple[_Document, ...]


@dataclass(frozen=True, slots=True)
class _Reply:
    request_id: int
    findings: tuple[dict[str, object], ...]
    failures: tuple[str, ...]


def _scan_failed(path: str = SKILL_MD.as_posix()) -> MarkdownScan:
    return MarkdownScan((), (path,))


def scan_markdown(skill: Skill, rule_ids: tuple[str, ...]) -> MarkdownScan:
    documents = _documents(skill)
    if not documents or not rule_ids:
        return MarkdownScan((), ())
    batches = _batches(documents, _POOL.limit)
    if len(batches) == 1:
        reply = _POOL.exchange(_Request(rule_ids, documents), _TIMEOUT_SECONDS)
        if reply is None:
            return _scan_failed()
        replies = [reply]
    else:
        # A skill with many documents spreads across the workers.
        with ThreadPoolExecutor(len(batches)) as threads:
            answers = list(
                threads.map(
                    lambda batch: _POOL.exchange(_Request(rule_ids, batch), _TIMEOUT_SECONDS),
                    batches,
                )
            )
        replies = [
            _Reply(0, (), tuple(item.path for item in batch)) if answer is None else answer
            for batch, answer in zip(batches, answers, strict=True)
        ]
    hits: list[MarkdownHit] = []
    failures: list[str] = []
    for reply in replies:
        failures.extend(reply.failures)
        for item in reply.findings:
            hits.append(
                MarkdownHit(
                    str(item["rule_id"]),
                    Finding(
                        str(item["message"]),
                        str(item["path"]),
                        _position(item["line"]),
                        _position(item["column"]),
                    ),
                )
            )
    return MarkdownScan(tuple(hits), tuple(sorted(failures)))


def _batches(documents: tuple[_Document, ...], limit: int) -> list[tuple[_Document, ...]]:
    size = sum(len(item.text) for item in documents)
    count = min(limit, len(documents), size // _BATCH_CHARS + 1)
    if count < 2:
        return [documents]
    # Largest first into the lightest batch keeps the workers evenly loaded.
    bins: list[list[_Document]] = [[] for _ in range(count)]
    loads = [0] * count
    for item in sorted(documents, key=lambda item: -len(item.text)):
        lightest = loads.index(min(loads))
        bins[lightest].append(item)
        loads[lightest] += len(item.text)
    return [tuple(sorted(batch, key=lambda item: item.path)) for batch in bins if batch]


def _position(value: object) -> int | None:
    if value is None or isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _documents(skill: Skill) -> tuple[_Document, ...]:
    found: list[_Document] = []
    for file in skill.files:
        if file.text is None or file.path.suffix not in MARKDOWN_SUFFIXES:
            continue
        if is_legal_root(file.path):
            continue
        if file.path == SKILL_MD:
            document = skill.skill_md
            if not isinstance(document, SkillMdFenced):
                continue
            text = document.body
            shift = document.body_start_line - 1
        else:
            text = file.text
            shift = 0
        if not text.strip():
            continue
        found.append(_Document(file.path.as_posix(), text, shift))
    return tuple(found)


class _LineReader:
    def __init__(self, stream: IO[bytes]) -> None:
        self._queue: queue.Queue[bytes] = queue.Queue()
        # Daemon so a blocked read cannot keep the parent alive at exit.
        self._thread = threading.Thread(target=self._read, args=(stream,), daemon=True)
        self._thread.start()

    def _read(self, stream: IO[bytes]) -> None:
        try:
            while True:
                line = stream.readline()
                self._queue.put(line)
                if line == b"":
                    return
        except OSError:
            self._queue.put(b"")

    def readline(self, timeout: float) -> bytes | None:
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def join(self) -> None:
        self._thread.join(_JOIN_SECONDS)


class _MarkdownChild:
    def __init__(self) -> None:
        self._phase = _Phase.NOT_STARTED
        self._process: subprocess.Popen[bytes] | None = None
        self._temp: tempfile.TemporaryDirectory[str] | None = None
        self._reader: _LineReader | None = None
        self._next_id = 0
        self._closed = False
        self._lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        atexit.register(self.close)
        if hasattr(os, "register_at_fork"):
            # Snapshot ownership between starts and stops, without waiting for an exchange.
            os.register_at_fork(
                before=self._lifecycle_lock.acquire,
                after_in_parent=self._lifecycle_lock.release,
                after_in_child=self._after_fork,
            )

    def _after_fork(self) -> None:
        process = self._process
        self._phase = _Phase.NOT_STARTED
        self._process = None
        self._temp = None
        self._reader = None
        self._next_id = 0
        self._closed = False
        self._lock = threading.Lock()
        self._lifecycle_lock.release()
        if process is not None:
            # Prevent Popen's finalizer from waiting on the parent's pid.
            process.returncode = 0
            for pipe in (process.stdin, process.stdout):
                if pipe is not None:
                    pipe.close()

    def exchange(self, request: _Request, timeout: float) -> _Reply | None:
        with self._lock:
            reply = None
            try:
                if self._phase is not _Phase.READY:
                    self._start()
                process = self._process
                if self._phase is _Phase.READY and process is not None:
                    if process.poll() is not None:
                        self._start()
                if self._phase is _Phase.READY:
                    reply = self._round_trip(request, timeout)
                return reply
            finally:
                if reply is None:
                    # A late reply, including after an interrupt, belongs to this scan.
                    self._stop()

    def close(self) -> None:
        acquired = self._lock.acquire(timeout=_STOP_SECONDS)
        try:
            self._closed = True
            self._stop()
        finally:
            if acquired:
                self._lock.release()

    def _start(self) -> None:
        if self._closed:
            self._phase = _Phase.DEAD
            return
        self._stop()
        with self._lifecycle_lock:
            # A fork drops its copy of this object without removing the parent's directory.
            temp = tempfile.TemporaryDirectory(delete=False)
            self._temp = temp
            try:
                self._process = subprocess.Popen(
                    [sys.executable, "-m", "skillint._markdown", _CLEANUP_CWD],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    cwd=temp.name,
                    bufsize=0,
                )
            except OSError:
                return
            if self._process.stdin is None or self._process.stdout is None:
                return
            self._reader = _LineReader(self._process.stdout)
            self._phase = _Phase.READY

    def _round_trip(self, request: _Request, timeout: float) -> _Reply | None:
        process = self._process
        reader = self._reader
        if process is None or reader is None:
            return None
        self._next_id += 1
        request_id = self._next_id
        payload = _encode(request_id, request)
        started = time.monotonic()
        if not _send(process, payload, timeout):
            return None
        remaining = timeout - (time.monotonic() - started)
        if remaining <= 0:
            return None
        line = reader.readline(remaining)
        if line is None or not line.endswith(b"\n"):
            return None
        return _decode(line, request_id)

    def _stop(self) -> None:
        with self._lifecycle_lock:
            process = self._process
            reader = self._reader
            temp = self._temp
            self._phase = _Phase.DEAD
            if process is not None:
                _stop_process(process)
            if reader is not None:
                reader.join()
            if temp is not None:
                temp.cleanup()
            self._process = None
            self._reader = None
            self._temp = None


def _encode(request_id: int, request: _Request) -> bytes:
    return (
        json.dumps(
            {
                "id": request_id,
                "rules": request.rules,
                "documents": [
                    {"path": item.path, "text": item.text, "shift": item.shift}
                    for item in request.documents
                ],
            },
            separators=(",", ":"),
        ).encode()
        + b"\n"
    )


def _send(process: subprocess.Popen[bytes], payload: bytes, timeout: float) -> bool:
    done: queue.Queue[BaseException | None] = queue.Queue()

    def write() -> None:
        try:
            stdin = process.stdin
            if stdin is None:
                raise BrokenPipeError
            stdin.write(payload)
            stdin.flush()
        except BaseException as exc:
            done.put(exc)
            return
        done.put(None)

    # The write can block once the pipe fills. The scan timeout has to cover it.
    threading.Thread(target=write, daemon=True).start()
    try:
        error = done.get(timeout=timeout)
    except queue.Empty:
        return False
    return error is None


def _decode(line: bytes, request_id: int) -> _Reply | None:
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or data.get("id") != request_id:
        return None
    raw_findings = data.get("findings", ())
    raw_failures = data.get("failures", ())
    if not isinstance(raw_findings, list) or not isinstance(raw_failures, list):
        return None
    findings: list[dict[str, object]] = []
    for item in raw_findings:
        if not isinstance(item, dict):
            return None
        findings.append(item)
    failures: list[str] = []
    for path in raw_failures:
        if isinstance(path, str) and path:
            failures.append(path)
    return _Reply(request_id, tuple(findings), tuple(failures))


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.stdin is not None:
        try:
            process.stdin.close()
        except OSError:
            pass
    try:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=_STOP_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        else:
            process.wait()
    except OSError:
        pass
    if process.stdout is not None:
        try:
            process.stdout.close()
        except OSError:
            pass


class _Pool:
    """Hand each scan an idle child. One child serves every scan unless a caller asks for more."""

    def __init__(self, first: _MarkdownChild) -> None:
        self._children = [first]
        self._idle = [first]
        self._ready = threading.Condition()
        self.limit = 1
        if hasattr(os, "register_at_fork"):
            os.register_at_fork(after_in_child=self._after_fork)

    def _after_fork(self) -> None:
        # A child that another thread held at the fork would never come back.
        self._idle = list(self._children)
        self._ready = threading.Condition()

    def exchange(self, request: _Request, timeout: float) -> _Reply | None:
        child = self._take()
        try:
            return child.exchange(request, timeout)
        finally:
            with self._ready:
                self._idle.append(child)
                self._ready.notify()

    def _take(self) -> _MarkdownChild:
        with self._ready:
            while True:
                if self._idle:
                    return self._idle.pop()
                if len(self._children) < self.limit:
                    child = _MarkdownChild()
                    self._children.append(child)
                    return child
                self._ready.wait()


_CHILD = _MarkdownChild()
_POOL = _Pool(_CHILD)


def markdown_workers(count: int | None = None) -> int:
    """Let scans use up to `count` child processes. Returns the limit now in force.

    The default of one child suits a library caller. The command line raises it so a
    collection scans in parallel. Without a count, the limit follows the CPU count.
    """
    if count is None:
        count = min(_MAX_WORKERS, os.process_cpu_count() or 1)
    _POOL.limit = max(1, count)
    return _POOL.limit


def worker_limit() -> int:
    return _POOL.limit


def main() -> None:
    import logging

    from pymarkdown.api import PyMarkdownApi, PyMarkdownApiException

    logging.disable(logging.CRITICAL)
    stdout = _stdio()
    sys.stdout = sys.stderr
    try:
        for line in sys.stdin:
            if not line.strip():
                continue
            _write(stdout, _scan_request(line, PyMarkdownApi, PyMarkdownApiException))
    finally:
        sys.stdout = stdout


def _stdio() -> io.TextIOWrapper:
    if not isinstance(sys.stdin, io.TextIOWrapper) or not isinstance(sys.stdout, io.TextIOWrapper):
        raise RuntimeError("markdown child stdio is not a text pipe")
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    return sys.stdout


def _scan_request(
    line: str,
    api_type: type,
    error_type: type[BaseException],
) -> dict[str, object]:
    payload = json.loads(line)
    api = api_type().disable_rule_by_identifier("*")
    for rule_id in payload["rules"]:
        api = api.enable_rule_by_identifier(rule_id)
    findings: list[dict[str, object]] = []
    failures: list[str] = []
    for document in payload["documents"]:
        try:
            result = api.scan_string(document["text"])
        except error_type:
            failures.append(document["path"])
            continue
        shift = document["shift"]
        for failure in result.scan_failures:
            message = failure.rule_description
            extra = failure.extra_error_information
            if extra:
                message = f"{message}: {extra}"
            findings.append(
                {
                    "rule_id": failure.rule_id,
                    "path": document["path"],
                    "line": failure.line_number + shift,
                    "column": failure.column_number,
                    "message": message,
                }
            )
    return {"id": payload["id"], "findings": findings, "failures": failures}


def _write(stdout: TextIO, payload: dict[str, object]) -> None:
    json.dump(payload, stdout, separators=(",", ":"))
    stdout.write("\n")
    # Pipe stdout is block-buffered. A missing flush stalls the parent until timeout.
    stdout.flush()


def _remove_cwd(cwd: str) -> None:
    os.chdir(os.pardir)
    try:
        os.rmdir(cwd)
    except FileNotFoundError:
        pass


def _run_owned_child() -> None:
    cwd = os.getcwd()

    def terminate(signum: int, frame: object) -> None:
        # pymarkdown catches SystemExit and would report a partial scan as complete.
        try:
            _remove_cwd(cwd)
        finally:
            os._exit(128 + signum)

    signal.signal(signal.SIGTERM, terminate)
    try:
        main()
    finally:
        # The parent may send SIGTERM just as EOF has already ended the scan loop.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        _remove_cwd(cwd)


if __name__ == "__main__":
    if sys.argv[1:] == [_CLEANUP_CWD]:
        _run_owned_child()
    else:
        main()
