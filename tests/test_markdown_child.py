import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from skillint import load_skill
from skillint._markdown import scan_markdown

FIXTURES = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).resolve().parents[1]
_LATE = {
    "id": 1,
    "findings": [
        {
            "rule_id": "MD999",
            "path": "SKILL.md",
            "line": 1,
            "column": 1,
            "message": "late",
        }
    ],
    "failures": [],
}


def _run(source: str, *args: str, timeout: float = 30) -> subprocess.CompletedProcess[str]:
    return _python("-c", source, *args, timeout=timeout)


def _python(*args: str, timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def _ok(completed: subprocess.CompletedProcess[str]) -> None:
    assert completed.returncode == 0, completed.stderr + completed.stdout


_SHARE = r"""
import subprocess
import sys
from pathlib import Path

started = []
real_popen = subprocess.Popen


def counting_popen(*args, **kwargs):
    started.append((list(args[0]), kwargs.get("cwd")))
    return real_popen(*args, **kwargs)


subprocess.Popen = counting_popen

from skillint import load_skill
from skillint._markdown import MarkdownScan, scan_markdown

fixtures = Path(sys.argv[1])


def load(name):
    return load_skill(fixtures / name / name)


def found(result):
    return [
        (hit.markdown_id, hit.finding.path, hit.finding.line, hit.finding.column)
        for hit in result.hits
    ]


assert scan_markdown(load("body-empty"), ("MD042",)) == MarkdownScan((), ())
assert scan_markdown(load("markdown-empty-link"), ()) == MarkdownScan((), ())
assert started == []

first = scan_markdown(load("markdown-empty-link"), ("MD042",))
second = scan_markdown(load("markdown-fence"), ("MD040",))
assert len(started) == 1, started
argv, cwd = started[0]
assert argv == [sys.executable, "-m", "skillint._markdown", "--cleanup-cwd"]
assert cwd
assert Path(cwd) != Path.cwd()
assert not (Path(cwd) / ".pymarkdown").exists()
assert found(first) == [("MD042", "SKILL.md", 7, 5)]
assert first.failures == ()
assert found(second) == [("MD040", "SKILL.md", 7, 1)]
assert second.failures == ()
assert "pymarkdown" not in sys.modules
"""

_CONCURRENT = r"""
import subprocess
import sys
import threading
from pathlib import Path

started = []
real_popen = subprocess.Popen


def counting_popen(*args, **kwargs):
    started.append(1)
    return real_popen(*args, **kwargs)


subprocess.Popen = counting_popen

from skillint import load_skill
from skillint._markdown import scan_markdown

fixtures = Path(sys.argv[1])
empty = load_skill(fixtures / "markdown-empty-link" / "markdown-empty-link")
fence = load_skill(fixtures / "markdown-fence" / "markdown-fence")
errors = []


def worker(skill, rule, line, column):
    for _ in range(6):
        result = scan_markdown(skill, (rule,))
        got = [
            (hit.markdown_id, hit.finding.path, hit.finding.line, hit.finding.column)
            for hit in result.hits
        ]
        if got != [(rule, "SKILL.md", line, column)] or result.failures:
            errors.append((got, result.failures))


threads = [
    threading.Thread(target=worker, args=(empty, "MD042", 7, 5)),
    threading.Thread(target=worker, args=(fence, "MD040", 7, 1)),
]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
assert errors == [], errors
assert len(started) == 1, len(started)
"""

_BAD_CHILD = r"""
import json
import subprocess
import sys
import time
from pathlib import Path

mode = sys.argv[2]
late = json.dumps(
    {
        "id": 1,
        "findings": [
            {
                "rule_id": "MD999",
                "path": "SKILL.md",
                "line": 1,
                "column": 1,
                "message": "late",
            }
        ],
        "failures": [],
    }
).encode() + b"\n"
scripts = {
    "start-error": (b"", 0.0),
    "garbage": (b"not-json\n", 0.0),
    "eof": (b"", 0.0),
    "partial": (b'{"id":1,"findings":', 0.0),
    "timeout": (late, 2.0),
}
line, delay = scripts[mode]


class _Stdin:
    def __init__(self):
        self.closed = False

    def write(self, data):
        if self.closed:
            raise BrokenPipeError
        return len(data)

    def flush(self):
        if self.closed:
            raise BrokenPipeError

    def close(self):
        self.closed = True


class _Stdout:
    def __init__(self, payload, pause):
        self._payload = payload
        self._pause = pause
        self._done = False

    def readline(self):
        if self._done:
            return b""
        if self._pause:
            time.sleep(self._pause)
        self._done = True
        return self._payload

    def close(self):
        return None


class _Fake:
    def __init__(self, payload, pause):
        self.stdin = _Stdin()
        self.stdout = _Stdout(payload, pause)
        self.pid = 999999
        self.returncode = None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def terminate(self):
        self.returncode = -15
        self.stdin.close()

    def kill(self):
        self.returncode = -9
        self.stdin.close()


calls = {"n": 0}
real_popen = subprocess.Popen


def popen(*args, **kwargs):
    calls["n"] += 1
    if calls["n"] <= 2:
        if mode == "start-error":
            raise OSError("could not start the child")
        return _Fake(line, delay)
    return real_popen(*args, **kwargs)


subprocess.Popen = popen

from skillint import lint_skill, load_skill
from skillint._markdown import MarkdownScan, scan_markdown
import skillint._markdown as markdown

markdown._TIMEOUT_SECONDS = 0.15
fixtures = Path(sys.argv[1])
empty = load_skill(fixtures / "markdown-empty-link" / "markdown-empty-link")
fence = load_skill(fixtures / "markdown-fence" / "markdown-fence")
started = time.monotonic()
first = scan_markdown(empty, ("MD042",))
elapsed = time.monotonic() - started
assert first == MarkdownScan((), ("SKILL.md",)), first
assert all(hit.markdown_id != "MD999" for hit in first.hits)
report = lint_skill(empty)
locations = []
for item in report.diagnostics:
    location = item.path
    if item.line is not None:
        location = f"{location}:{item.line}"
        if item.column is not None:
            location = f"{location}:{item.column}"
    locations.append(f"{item.severity.name} {item.rule_id} {location}")
assert locations == ["WARN skill.markdown-scan SKILL.md"], locations
assert report.diagnostics[0].message == "markdown scan failed"
markdown._TIMEOUT_SECONDS = 30
second = scan_markdown(fence, ("MD040",))
got = [
    (hit.markdown_id, hit.finding.path, hit.finding.line, hit.finding.column)
    for hit in second.hits
]
assert got == [("MD040", "SKILL.md", 7, 1)], (got, second.failures)
assert second.failures == ()
assert all(hit.markdown_id != "MD999" for hit in second.hits)
assert calls["n"] == 3, calls["n"]
if mode == "timeout":
    assert elapsed < 1, elapsed
"""

_CLEANUP = r"""
import atexit
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

tempfile.tempdir = sys.argv[3]
started = []
real_popen = subprocess.Popen


def tracking_popen(*args, **kwargs):
    # The test's capture pipe stays open until the orphan exits, even if PID 1 never reaps it.
    kwargs["stderr"] = sys.stderr
    process = real_popen(*args, **kwargs)
    started.append((process, Path(kwargs["cwd"])))
    return process


def report_reaped():
    [(process, _)] = started
    if process.returncode is not None:
        print("child reaped", flush=True)


atexit.register(report_reaped)
subprocess.Popen = tracking_popen

from skillint.cli import run

mode = sys.argv[2]
code = run(["lint", sys.argv[1]])
[(process, cwd)] = started
assert process.poll() is None
assert cwd.is_dir(), cwd
print(cwd, flush=True)
if mode == "systemexit":
    raise SystemExit(code)
if mode == "exception":
    raise RuntimeError("cleanup")
if mode == "sigkill":
    os.kill(os.getpid(), signal.SIGKILL)
os._exit(code)
"""

_POOL_CLEANUP = r"""
import json
import multiprocessing as mp
import subprocess
import sys
import tempfile
from pathlib import Path

from skillint import lint_skill, load_skill


def initialize(barrier, temp_root):
    global both_workers
    both_workers = barrier
    tempfile.tempdir = temp_root


def lint(skill_path):
    started = []
    real_popen = subprocess.Popen

    def tracking_popen(*args, **kwargs):
        kwargs["stderr"] = sys.stderr
        process = real_popen(*args, **kwargs)
        started.append((process, Path(kwargs["cwd"])))
        return process

    subprocess.Popen = tracking_popen
    try:
        report = lint_skill(load_skill(skill_path))
    finally:
        subprocess.Popen = real_popen
    assert any(item.rule_id == "markdown.MD042" for item in report.diagnostics)
    [(process, cwd)] = started
    assert process.poll() is None
    assert cwd.is_dir(), cwd
    both_workers.wait(timeout=15)
    return str(cwd)


if __name__ == "__main__":
    ctx = mp.get_context(sys.argv[1])
    with ctx.Pool(2, initializer=initialize, initargs=(ctx.Barrier(2), sys.argv[3])) as pool:
        paths = pool.map(lint, [Path(sys.argv[2])] * 2)
        pool.close()
        pool.join()
    print(json.dumps(paths))
"""


_SCAN_SETUP = r"""
import subprocess
import sys
from pathlib import Path

from skillint import load_skill
from skillint._markdown import scan_markdown

fixtures = Path(sys.argv[1])
empty = load_skill(fixtures / "markdown-empty-link" / "markdown-empty-link")
fence = load_skill(fixtures / "markdown-fence" / "markdown-fence")


def assert_hit(result, rule, column):
    hits = [
        (hit.markdown_id, hit.finding.path, hit.finding.line, hit.finding.column)
        for hit in result.hits
    ]
    assert (hits, result.failures) == ([(rule, "SKILL.md", 7, column)], ()), result
"""

_FORK = (
    _SCAN_SETUP
    + r"""
import os
import signal
import threading

from skillint._markdown import _CHILD

mode = sys.argv[2]
started = []
real_popen = subprocess.Popen


def tracking_popen(*args, **kwargs):
    process = real_popen(*args, **kwargs)
    started.append((process, Path(kwargs["cwd"])))
    return process


subprocess.Popen = tracking_popen
assert_hit(scan_markdown(empty, ("MD042",)), "MD042", 5)
[(original, cwd)] = started
held = threading.Event()
release = threading.Event()


def hold_lock():
    with _CHILD._lock:
        held.set()
        release.wait()


if mode == "scan-with-held-lock":
    holder = threading.Thread(target=hold_lock)
    holder.start()
    assert held.wait(timeout=5)

pid = os.fork()
if pid == 0:
    signal.alarm(5)
    if mode != "exit":
        assert_hit(scan_markdown(fence, ("MD040",)), "MD040", 1)
        assert len(started) == 2
        worker, worker_cwd = started[1]
        assert worker.pid != original.pid and worker_cwd != cwd
    sys.exit(0)
if mode == "scan-with-held-lock":
    release.set()
    holder.join()
_, status = os.waitpid(pid, 0)
assert os.waitstatus_to_exitcode(status) == 0, os.waitstatus_to_exitcode(status)
assert original.poll() is None
assert cwd.is_dir(), cwd
assert_hit(scan_markdown(fence, ("MD040",)), "MD040", 1)
assert started == [(original, cwd)]
"""
)


_DEAD_CHILD = (
    _SCAN_SETUP
    + r"""
from skillint._markdown import MarkdownScan

started = []
real_popen = subprocess.Popen
mode = sys.argv[2]


def tracking_popen(argv, **kwargs):
    assert len(started) < 2, "more than one restart"
    dead_on_start = bool(started) and mode == "dead-replacement"
    if dead_on_start:
        argv = [sys.executable, "-c", "raise SystemExit(7)"]
    process = real_popen(argv, **kwargs)
    started.append(process)
    if dead_on_start:
        assert process.wait(timeout=5) == 7
    return process


subprocess.Popen = tracking_popen
assert_hit(scan_markdown(empty, ("MD042",)), "MD042", 5)
[original] = started
original.kill()
original.wait(timeout=5)
result = scan_markdown(fence, ("MD040",))
if mode == "dead-replacement":
    assert result == MarkdownScan((), ("SKILL.md",)), result
else:
    assert_hit(result, "MD040", 1)
assert len(started) == 2, len(started)
"""
)


_UNTERMINATED_REPLY = (
    _SCAN_SETUP
    + r"""
from skillint._markdown import MarkdownScan

real_popen = subprocess.Popen
started = []


def substitute_popen(argv, **kwargs):
    if not started:
        argv = [
            sys.executable,
            "-c",
            'import sys; sys.stdin.buffer.readline(); '
            'sys.stdout.write(\'{"id":1,"findings":[],"failures":[]}\'); '
            'raise SystemExit(7)',
        ]
    process = real_popen(argv, **kwargs)
    started.append(process)
    return process


subprocess.Popen = substitute_popen
result = scan_markdown(empty, ("MD042",))
assert result == MarkdownScan((), ("SKILL.md",)), result
assert_hit(scan_markdown(fence, ("MD040",)), "MD040", 1)
assert len(started) == 2, len(started)
"""
)


_INTERRUPT = (
    _SCAN_SETUP
    + r"""
import skillint._markdown as markdown

send = markdown._send


def interrupted_send(process, payload, timeout):
    assert send(process, payload, timeout)
    raise KeyboardInterrupt


markdown._send = interrupted_send
try:
    scan_markdown(empty, ("MD042",))
except KeyboardInterrupt:
    pass
else:
    raise AssertionError("expected KeyboardInterrupt")
finally:
    markdown._send = send
assert_hit(scan_markdown(fence, ("MD040",)), "MD040", 1)
"""
)


_CHILD_EXIT = (
    _SCAN_SETUP
    + r"""
import signal
import tempfile

import skillint._markdown as markdown

tempfile.tempdir = sys.argv[3]
real_popen = subprocess.Popen
started = []


def tracking_popen(*args, **kwargs):
    process = real_popen(*args, **kwargs)
    started.append((process, Path(kwargs["cwd"])))
    return process


subprocess.Popen = tracking_popen
assert_hit(scan_markdown(empty, ("MD042",)), "MD042", 5)
[(process, cwd)] = started
assert cwd.is_dir(), cwd
mode = sys.argv[2]
if mode == "sigterm":
    process.send_signal(signal.SIGTERM)
else:
    def interrupted_stop(process):
        if mode == "interrupt-after-eof":
            process.stdin.close()
        raise KeyboardInterrupt

    stop_process = markdown._stop_process
    markdown._stop_process = interrupted_stop
    try:
        markdown._CHILD.close()
    except KeyboardInterrupt:
        pass
    else:
        raise AssertionError("expected KeyboardInterrupt")
    finally:
        markdown._stop_process = stop_process

if mode == "interrupt-before-eof":
    assert process.poll() is None
    assert cwd.is_dir(), cwd
    process.kill()
    process.wait(timeout=8)
    markdown._CHILD.close()
elif mode == "sigterm":
    assert process.wait(timeout=8) == 128 + signal.SIGTERM
else:
    assert process.wait(timeout=8) == 0
assert not cwd.exists(), cwd
"""
)


def test_two_scans_share_one_child() -> None:
    _ok(_run(_SHARE, str(FIXTURES)))


def test_concurrent_scans_share_one_child_and_do_not_mix() -> None:
    _ok(_run(_CONCURRENT, str(FIXTURES), timeout=60))


@pytest.mark.parametrize("mode", ["start-error", "garbage", "eof", "partial", "timeout"])
def test_bad_child_fails_that_scan_and_the_next_succeeds(mode: str) -> None:
    _ok(_run(_BAD_CHILD, str(FIXTURES), mode, timeout=15))


@pytest.mark.parametrize(
    "mode",
    [
        "systemexit",
        "exception",
        "osexit",
        pytest.param(
            "sigkill",
            marks=pytest.mark.skipif(
                not hasattr(signal, "SIGKILL"), reason="SIGKILL is unavailable"
            ),
        ),
    ],
)
def test_child_is_gone_when_the_parent_exits(mode: str, tmp_path: Path) -> None:
    skill = FIXTURES / "markdown-empty-link" / "markdown-empty-link"
    completed = _run(_CLEANUP, str(skill), mode, str(tmp_path), timeout=10)
    if mode == "exception":
        assert completed.returncode != 0, completed.stderr
        assert "RuntimeError: cleanup" in completed.stderr
    elif mode == "sigkill":
        assert completed.returncode == -signal.SIGKILL, completed
    else:
        _ok(completed)
    lines = completed.stdout.splitlines()
    if mode in {"systemexit", "exception"}:
        assert lines.pop() == "child reaped", completed
    cwd = Path(lines[-1])
    assert cwd.parent == tmp_path
    assert not cwd.exists(), cwd


@pytest.mark.parametrize(
    "method",
    [
        pytest.param(
            "fork",
            marks=pytest.mark.skipif(not hasattr(os, "fork"), reason="os.fork is unavailable"),
        ),
        "spawn",
    ],
)
def test_pool_workers_leave_no_markdown_directories(method: str, tmp_path: Path) -> None:
    script = tmp_path / "pool_cleanup.py"
    script.write_text(_POOL_CLEANUP, encoding="utf-8")
    skill = FIXTURES / "markdown-empty-link" / "markdown-empty-link"
    completed = _python(str(script), method, str(skill), str(tmp_path), timeout=30)
    _ok(completed)
    paths = {Path(path) for path in json.loads(completed.stdout)}
    assert len(paths) == 2
    assert all(path.parent == tmp_path for path in paths)
    assert (remaining := {path for path in paths if path.exists()}) == set(), remaining


@pytest.mark.parametrize(
    "mode",
    [
        "interrupt-after-eof",
        "interrupt-before-eof",
        pytest.param(
            "sigterm",
            marks=pytest.mark.skipif(os.name != "posix", reason="requires catchable POSIX SIGTERM"),
        ),
    ],
)
def test_child_cleans_its_directory_on_exit(mode: str, tmp_path: Path) -> None:
    _ok(_run(_CHILD_EXIT, str(FIXTURES), mode, str(tmp_path), timeout=15))


@pytest.mark.skipif(os.name != "posix", reason="requires catchable POSIX SIGTERM")
def test_sigterm_mid_scan_sends_no_reply(tmp_path: Path) -> None:
    cwd = tmp_path / "child"
    cwd.mkdir()
    child = subprocess.Popen(
        [sys.executable, "-m", "skillint._markdown", "--cleanup-cwd"],
        cwd=cwd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    assert child.stdin is not None and child.stdout is not None

    def request(request_id: int, text: str) -> None:
        document = {"path": "big.md", "text": text, "shift": 0}
        payload = {"id": request_id, "rules": ["MD012"], "documents": [document]}
        child.stdin.write(json.dumps(payload).encode() + b"\n")
        child.stdin.flush()

    request(1, "# Ready\n")
    assert json.loads(child.stdout.readline())["id"] == 1
    sections = "".join(f"## Section {index}\n\nText {index}.\n\n" for index in range(1500))
    request(2, sections + "\n\n\nEnd.\n")
    time.sleep(0.5)
    child.send_signal(signal.SIGTERM)
    reply, _ = child.communicate(timeout=10)

    assert reply == b"", "an interrupted scan must not answer"
    assert child.returncode == 128 + signal.SIGTERM
    assert not cwd.exists(), cwd


@pytest.mark.skipif(not hasattr(os, "fork"), reason="os.fork is unavailable")
@pytest.mark.parametrize("mode", ["scan", "exit", "scan-with-held-lock"])
def test_fork_does_not_disturb_the_parent_markdown_child(mode: str) -> None:
    _ok(_run(_FORK, str(FIXTURES), mode, timeout=20))


@pytest.mark.parametrize("mode", ["healthy-replacement", "dead-replacement"])
def test_dead_child_is_replaced_at_most_once_before_the_scan(mode: str) -> None:
    _ok(_run(_DEAD_CHILD, str(FIXTURES), mode, timeout=15))


def test_unterminated_reply_fails_that_scan_and_the_next_succeeds() -> None:
    _ok(_run(_UNTERMINATED_REPLY, str(FIXTURES), timeout=15))


def test_interrupted_scan_propagates_and_the_next_succeeds() -> None:
    _ok(_run(_INTERRUPT, str(FIXTURES), timeout=15))


def test_caller_cwd_config_does_not_change_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = {"plugins": {"md003": {"style": "setext"}}}
    (tmp_path / ".pymarkdown").write_text(json.dumps(config), encoding="utf-8")
    proof = _run(
        r"""
import json
import os
import sys

os.chdir(sys.argv[1])
from pymarkdown.api import PyMarkdownApi

result = (
    PyMarkdownApi()
    .disable_rule_by_identifier("*")
    .enable_rule_by_identifier("MD003")
    .enable_rule_by_identifier("MD042")
    .scan_string("# Check\n\nSee []().\n")
)
print(json.dumps([item.rule_id for item in result.scan_failures]))
""",
        str(tmp_path),
    )
    _ok(proof)
    assert "MD003" in json.loads(proof.stdout)
    monkeypatch.chdir(tmp_path)
    skill = load_skill(FIXTURES / "markdown-empty-link" / "markdown-empty-link")
    result = scan_markdown(skill, ("MD003", "MD042"))
    assert [(hit.markdown_id, hit.finding.line, hit.finding.column) for hit in result.hits] == [
        ("MD042", 7, 5)
    ]
    assert result.failures == ()
