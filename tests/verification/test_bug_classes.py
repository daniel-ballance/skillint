"""Whole classes of bug that once needed a review to find. Each test failed on the old code."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

_SKILL = "---\nname: demo\ndescription: Checks a thing. Use when checking.\n---\n# Demo\n\nBody.\n"
_RUN = "from skillint.cli import main; main()"
_HOSTILE = "x\x1b[31m\x7f\u202e\n::error::forged"
_CONTROL = re.compile("[\x00-\x09\x0b-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")


def _hostile_collection(root: Path) -> None:
    """Put a hostile name everywhere a scanned tree can supply one."""
    references = root / "demo/references"
    references.mkdir(parents=True)
    (root / "demo/SKILL.md").write_text(_SKILL, encoding="utf-8")
    (references / f"{_HOSTILE}.md").write_text("# Extra\n", encoding="utf-8")
    (root / "plain").mkdir()
    (root / f"link-{_HOSTILE}").symlink_to(root / "plain", target_is_directory=True)
    try:
        (references / os.fsdecode(b"bytes-\x9b\xff.md")).write_text("# Extra\n", encoding="utf-8")
    except OSError:
        pass  # macOS refuses a name that is not UTF-8.


@pytest.mark.parametrize("encoding", ["utf-8:strict", "utf-8:surrogateescape", "ascii:strict"])
@pytest.mark.parametrize("style", ["text", "json", "github"])
def test_no_name_from_a_skill_controls_the_terminal_or_ends_the_run(
    tmp_path: Path, style: str, encoding: str
) -> None:
    _hostile_collection(tmp_path)
    for path, code in ((tmp_path, 1), (tmp_path / f"missing-{_HOSTILE}", 2)):
        done = subprocess.run(
            [sys.executable, "-c", _RUN, "lint", "--format", style, str(path)],
            capture_output=True,
            env={**os.environ, "PYTHONIOENCODING": encoding},
            timeout=60,
            check=False,
        )
        assert done.returncode == code, done.stderr.decode(errors="replace")
        for stream in (done.stdout, done.stderr):
            text = stream.decode("utf-8")
            assert _CONTROL.search(text) is None, f"unescaped control character in {text!r}"
            assert "\n::error::forged" not in text, "a name started a line of its own"
        if style == "json" and code == 1:
            paths = {item["path"] for item in json.loads(done.stdout)["diagnostics"]}
            assert f"references/{_HOSTILE}.md" in paths, "JSON must keep the exact name"
