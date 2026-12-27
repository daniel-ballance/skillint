"""The only way to the terminal. Ruff bans print, sys.stdout and sys.stderr elsewhere.

Paths, names and messages come from untrusted skills. Escaping here, on every line, means
no caller has to remember to do it. Control characters, line separators, bidirectional
overrides and undecodable bytes must not move the cursor, add lines or reorder text.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from typing import TextIO

_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff]")


def printable(text: str) -> str:
    return _UNSAFE.sub(lambda match: match[0].encode("unicode_escape").decode("ascii"), text)


def write_out(lines: Iterable[str]) -> None:
    """Write each item as exactly one line of standard output."""
    _write(sys.stdout, lines)


def write_err(lines: Iterable[str]) -> None:
    """Write each item as exactly one line of standard error."""
    _write(sys.stderr, lines)


def _write(stream: TextIO, lines: Iterable[str]) -> None:
    """Escape a character the stream cannot hold, too, instead of ending the run."""
    encoding = stream.encoding or "utf-8"
    text = "".join(f"{printable(line)}\n" for line in lines)
    stream.write(text.encode(encoding, "backslashreplace").decode(encoding))
