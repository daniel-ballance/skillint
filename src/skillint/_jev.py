from __future__ import annotations

import os
import sys
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from skillint._judge_types import (
    MODEL,
    Answer,
    Answered,
    Ask,
    AskKey,
    Oracle,
    Reply,
    Unavailable,
    answer_from_sdk,
)

API_KEY_ENV = "TYPESAFE_API_KEY"
CACHE_DIR_ENV = "SKILLINT_CACHE_DIR"
WORKERS = 4

type Send = Callable[[Ask], Reply]
type Connect = Callable[[], Send | Unavailable]


def jev_oracle(cache_dir: Path | None = None) -> Oracle:
    return JevOracle(AnswerCache(cache_dir or default_cache_dir()))


def default_cache_dir() -> Path:
    return _cache_base(sys.platform, os.environ, Path.home()) / "skillint" / "judge" / MODEL


def _cache_base(platform: str, env: Mapping[str, str], home: Path) -> Path:
    override = env.get(CACHE_DIR_ENV, "").strip()
    if override:
        return Path(override)
    if platform == "darwin":
        return home / "Library" / "Caches"
    if platform == "win32":
        local = env.get("LOCALAPPDATA", "").strip()
        return Path(local) if local else home / "AppData" / "Local"
    xdg = env.get("XDG_CACHE_HOME", "").strip()
    return Path(xdg) if xdg else home / ".cache"


class AnswerCache:
    def __init__(self, root: Path) -> None:
        self.root = root

    def get(self, key: AskKey) -> Answered | None:
        try:
            text = self._path(key).read_bytes().decode()
        except (OSError, UnicodeError):
            return None
        return Answered.from_json(text)

    def put(self, key: AskKey, answered: Answered) -> None:
        path = self._path(key)
        temporary = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
            with os.fdopen(handle, "w") as file:
                file.write(answered.to_json())
            os.replace(temporary, path)
            temporary = None
        except OSError:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass

    def _path(self, key: AskKey) -> Path:
        return self.root / key[:2] / f"{key}.json"


class JevOracle:
    def __init__(
        self, cache: AnswerCache, connect: Connect | None = None, workers: int = WORKERS
    ) -> None:
        self.cache = cache
        self._connect = _connect if connect is None else connect
        self.workers = workers
        self._sender: Send | Unavailable | None = None
        self._stopped: Unavailable | None = None
        self._lock = threading.Lock()

    def answer(self, asks: Sequence[Ask]) -> Mapping[AskKey, Reply]:
        unique = {ask.key: ask for ask in asks}
        replies: dict[AskKey, Reply] = {}
        misses: list[Ask] = []
        for key, ask in unique.items():
            hit = self.cache.get(key)
            if hit is None:
                misses.append(ask)
            else:
                replies[key] = hit
        if not misses:
            return replies
        with self._lock:
            stopped = self._stopped
        if stopped is not None:
            return replies | {ask.key: stopped for ask in misses}
        send = self._sender_once()
        if isinstance(send, Unavailable):
            self._stop(send)
            return replies | {ask.key: send for ask in misses}

        def one(ask: Ask) -> Reply:
            with self._lock:
                if self._stopped is not None:
                    return self._stopped
            try:
                reply = send(ask)
            except Exception:
                reply = Unavailable.NETWORK
            if isinstance(reply, Answered):
                self.cache.put(ask.key, reply)
                return reply
            self._stop(reply)
            return reply

        try:
            if self.workers == 1 or len(misses) == 1:
                for ask in misses:
                    replies[ask.key] = one(ask)
                return replies
            with ThreadPoolExecutor(self.workers) as pool:
                for ask, reply in zip(misses, pool.map(one, misses), strict=True):
                    replies[ask.key] = reply
            return replies
        finally:
            close = getattr(send, "close", None)
            if close is not None:
                close()

    def _stop(self, reply: Unavailable) -> None:
        if not reply.stops_the_run:
            return
        with self._lock:
            if self._stopped is None:
                self._stopped = reply

    def _sender_once(self) -> Send | Unavailable:
        if self._sender is None:
            self._sender = self._connect()
        return self._sender


class _SdkSend:
    def __init__(self, sdk: object) -> None:
        self._sdk = sdk
        self._local = threading.local()
        self._clients: list[object] = []
        self._lock = threading.Lock()
        self._generation = 0

    def __call__(self, ask: Ask) -> Reply:
        if getattr(self._local, "generation", None) != self._generation:
            try:
                client = getattr(self._sdk, "TypeSafeClient")(model=MODEL)
            except Exception as error:
                return _reason(error, connecting=True)
            self._local.client = client
            self._local.generation = self._generation
            with self._lock:
                self._clients.append(client)
        return _send(self._local.client, ask)

    def close(self) -> None:
        self._generation += 1
        with self._lock:
            owned = list(self._clients)
            self._clients.clear()
        for client in owned:
            closer = getattr(client, "close", None)
            if closer is None:
                continue
            try:
                closer()
            except Exception:
                pass


def _connect() -> Send | Unavailable:
    if not os.environ.get(API_KEY_ENV, "").strip():
        return Unavailable.NO_KEY
    try:
        import typesafe_sdk
    except ImportError:
        return Unavailable.NO_SDK
    return _SdkSend(typesafe_sdk)


def _send(client: object, ask: Ask) -> Reply:
    try:
        payload = ask.payload()
        response = getattr(client, "system_one")(
            state=payload["state"],
            questions=payload["questions"],
            model=MODEL,
        )
    except Exception as error:
        return _reason(error)
    if getattr(response, "model", None) != MODEL:
        return Unavailable.WRONG_MODEL
    parsed = _parse(response)
    if parsed is None:
        return Unavailable.REJECTED
    return parsed


def _parse(response: object) -> Answered | None:
    answers = getattr(response, "answers", None)
    if not isinstance(answers, dict) or not answers:
        return None
    parsed: dict[str, Answer] = {}
    for key, answer in answers.items():
        decoded = answer_from_sdk(answer)
        if decoded is None:
            return None
        parsed[key] = decoded
    return Answered(parsed)


def _reason(error: Exception, *, connecting: bool = False) -> Unavailable:
    try:
        import typesafe_sdk
    except ImportError:
        return Unavailable.NETWORK
    if isinstance(
        error,
        (typesafe_sdk.TypeSafeAuthenticationError, typesafe_sdk.TypeSafePermissionDeniedError),
    ):
        return Unavailable.AUTH
    if connecting and isinstance(error, typesafe_sdk.TypeSafeError):
        return Unavailable.AUTH
    if isinstance(error, typesafe_sdk.TypeSafeRateLimitError):
        return Unavailable.RATE_LIMITED
    if isinstance(
        error, (typesafe_sdk.TypeSafeAPIConnectionError, typesafe_sdk.TypeSafeInternalServerError)
    ):
        return Unavailable.NETWORK
    if isinstance(error, typesafe_sdk.TypeSafeError):
        return Unavailable.REJECTED
    return Unavailable.NETWORK
