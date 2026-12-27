"""Whole classes of bug that once needed a review to find. Each test failed on the old code."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from ruamel.yaml import YAML

from skillint import Frontmatter, Scalar, SkillMdFenced, Target
from skillint._parse import dump_frontmatter, parse_skill_md
from skillint.cli import run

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


_TRICKY = st.sampled_from(
    ["no", "on", "1:30", "010", "1_0", "=", "<<", "~", ".inf", "2026-12-24", "- a", "a: b"]
    + ["#", "---", "'", '"', "\\", "\t", "\n", "\r", " ", "\x85", "\u2028", "\u2029", "\ufeff"]
)
_VALUES = st.lists(st.one_of(_TRICKY, st.text(max_size=5)), max_size=5).map("".join)


@settings(max_examples=500, deadline=None)
@given(value=_VALUES)
@example("no")
@example("1:30")
@example("no\n")
@example("next\x85line")
@example("Use when " + "drafting notes for a release " * 12)
def test_every_string_survives_the_frontmatter_build_writes(value: str) -> None:
    fields = {"name": "demo", "description": value, "metadata": {"flag": value}}
    written = dump_frontmatter(dict(fields))
    block = written.removeprefix("---\n").removesuffix("---\n")
    assert len(block.split("\n")) == 5, f"each value must stay on one line: {block!r}"

    older = YAML(typ="safe", pure=True)
    older.version = (1, 1)
    assert older.load(block) == fields, "a YAML 1.1 host must read the same values"

    document = parse_skill_md(written)
    assert isinstance(document, SkillMdFenced)
    front = document.frontmatter
    assert isinstance(front, Frontmatter)
    description = front.field("description")
    assert isinstance(description, Scalar) and description.value == value


# Settings some hosts reject and others never see.
_HOST_SETTINGS: tuple[dict[str, str], ...] = (
    {},
    {"user-invocable": "maybe"},
    {"disable-model-invocation": "maybe"},
    {"background": "maybe"},
    {"context": "inline"},
    {"disable-model-invocation": "true", "user-invocable": "false"},
)


def test_build_and_lint_reject_the_same_skills(tmp_path: Path, capsys) -> None:
    exits: dict[tuple[int, Target], int] = {}
    for index, settings_ in enumerate(_HOST_SETTINGS):
        skill = tmp_path / str(index) / "demo"
        skill.mkdir(parents=True)
        front: dict[str, object] = {"name": "demo", "description": "Checks. Use when checking."}
        if settings_:
            front["metadata"] = settings_
        text = dump_frontmatter(front)
        (skill / "SKILL.md").write_text(text + "# Demo\n\nBody.\n", encoding="utf-8")
        for target in Target:
            options = ("--target", target.value, str(skill))
            linted = run(["lint", *options])
            built = run(["build", "--out", str(tmp_path / "out"), *options])
            capsys.readouterr()
            assert built == linted, f"{settings_} for {target.value}: {linted=} {built=}"
            exits[index, target] = linted
    rejected = {index for (index, _), code in exits.items() if code}
    accepted = {index for (index, _), code in exits.items() if not code}
    assert rejected == set(range(1, len(_HOST_SETTINGS))), "every bad setting needs a host error"
    assert accepted == set(range(len(_HOST_SETTINGS))), "every setting needs a host without one"
