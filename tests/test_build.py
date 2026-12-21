from __future__ import annotations

import json
import os
import shutil
from dataclasses import replace
from pathlib import Path, PurePosixPath

import pytest
from ruamel.yaml import YAML

from skillint import (
    BuildResult,
    BuiltFile,
    SkillFile,
    Target,
    build_collection,
    build_skill,
    load_skill,
    write_build,
)
from skillint.cli import run

_FIXTURES = Path(__file__).parent / "build-fixtures"
_COLLECTION = _FIXTURES / "collection"
_DEMO = _COLLECTION / "demo"
_ARENA = _COLLECTION / "arena"
_HOST_KEYS = {"argument-hint", "user-invocable", "model", "context", "agent", "hooks"}


def _files(result: BuildResult) -> dict[str, bytes]:
    assert result.ok, result.report
    (skill,) = result.skills
    return {file.path.as_posix(): file.data for file in skill.files}


def _document(data: bytes) -> tuple[dict, str]:
    opening, yaml, body = data.decode().split("---\n", 2)
    assert opening == ""
    parser = YAML(typ="safe")
    parser.version = (1, 2)
    return parser.load(yaml), body


@pytest.mark.parametrize("target", tuple(Target))
def test_frontmatter_projection(target: Target) -> None:
    files = _files(build_skill(load_skill(_DEMO), target))
    front, body = _document(files["SKILL.md"])
    expected = {
        "name": "demo",
        "description": "Build fixtures: exercise the host projection.",
        "license": "LICENSE.txt",
        "compatibility": "Requires a shell.",
        "allowed-tools": "Bash",
        "metadata": {"version": "1.2", "author": "Example"},
    }
    if target in {Target.PI, Target.CLAUDE_CODE}:
        expected["disable-model-invocation"] = True
    if target is Target.CLAUDE_CODE:
        expected.update(
            {
                "argument-hint": "[command]",
                "user-invocable": True,
                "model": "sonnet",
                "context": "fork",
                "agent": "Explore",
                "hooks": {
                    "PreToolUse": [
                        {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo ready"}]}
                    ]
                },
            }
        )
    assert front == expected
    assert body.startswith("# Demo\n")


@pytest.mark.parametrize("target", tuple(Target))
def test_metadata_pruning_and_structured_array(target: Target) -> None:
    raw = _FIXTURES / "only-host-keys" / "only-host-keys"
    files = _files(build_skill(load_skill(raw), target))
    front, _ = _document(files["SKILL.md"])
    assert "metadata" not in front
    if target is Target.CLAUDE_CODE:
        assert front["hooks"] == [{"type": "command", "command": "echo ready"}]
    else:
        assert not (_HOST_KEYS & front.keys())


@pytest.mark.parametrize("value", ["{invalid}", '{"x":NaN}', '"string"', "false", "42"])
def test_hooks_retains_strings_that_are_not_json_containers(tmp_path: Path, value: str) -> None:
    raw = tmp_path / "demo"
    raw.mkdir()
    (raw / "SKILL.md").write_text(
        f"---\nname: demo\ndescription: Build fixture.\nmetadata:\n"
        f"  hooks: '{value}'\n---\n# Demo\n"
    )
    files = _files(build_skill(load_skill(raw), Target.CLAUDE_CODE))
    front, _ = _document(files["SKILL.md"])
    assert front["hooks"] == value


def test_self_references_keep_link_and_text_spans_independent() -> None:
    files = _files(build_skill(load_skill(_DEMO), Target.PI))
    _, body = _document(files["SKILL.md"])
    assert (
        "Read [the note](references/deep/note.md), then open `references/deep/note.md` "
        "or `references/deep/note.md`." in body
    )
    note = files["references/deep/note.md"].decode()
    assert (
        "Use [root spelling](../../assets/preview.png) or "
        "[nested spelling](../../assets/preview.png), and open `assets/preview.png`." in note
    )


@pytest.mark.parametrize("target", [Target.PI, Target.CLAUDE_CODE, Target.CODEX])
def test_sibling_rewrites_preserve_markdown_and_suffixes(target: Target) -> None:
    result = build_collection([load_skill(_DEMO), load_skill(_ARENA)], [target])
    assert result.ok
    demo, arena = result.skills
    assert (demo.name, arena.name) == ("demo", "arena")
    _, body = _document(next(file.data for file in demo.files if file.path.name == "SKILL.md"))
    assert "[arena](../arena/SKILL.md#arena), [arena again](../arena/SKILL.md#arena)" in body
    assert "or the `elsewhere` skill." in body
    note = next(file.data.decode() for file in demo.files if file.path.name == "note.md")
    assert (
        "`[arena](../arena/SKILL.md?mode=brief#arena)` followed by "
        '[arena](<../../../arena/SKILL.md?mode=brief#arena> "Arena title") '
        "and [its directory](../../../arena/)." in note
    )
    assert (
        '> notes](../../../arena/SKILL.md) or [the reference](../../../arena/SKILL.md "Arena notes").'
        in note
    )


@pytest.mark.parametrize(
    ("target", "available"),
    [
        (Target.PI, ()),
        (Target.CLAUDE_DESKTOP, ("arena",)),
        (Target.CHATGPT_DESKTOP, ("arena",)),
    ],
)
def test_upload_and_missing_sibling_links_become_prose(
    target: Target, available: tuple[str, ...]
) -> None:
    files = _files(build_skill(load_skill(_DEMO), target, available_skills=available))
    _, body = _document(files["SKILL.md"])
    assert "Open the `arena` skill, the `arena` skill, or the `elsewhere` skill." in body
    assert "Use the `arena` skill." in body
    note = files["references/deep/note.md"].decode()
    assert (
        "Example `[arena](../arena/SKILL.md?mode=brief#arena)` followed by "
        "the `arena` skill and the `arena` skill." in note
    )
    assert "> Read the `arena` skill or the `arena` skill." in note
    assert "```markdown\n[arena](../arena/SKILL.md)\n```" in note


def test_build_uses_loaded_bytes_and_strips_dev_only_closure(tmp_path: Path) -> None:
    source = tmp_path / "demo"
    shutil.copytree(_DEMO, source)
    binary = (source / "assets/preview.png").read_bytes()
    legal_paths = ["LICENSE.md", "LICENSE.txt", "COPYRIGHT.md", "COPYRIGHT.txt"]
    legal = {path: (source / path).read_bytes() for path in legal_paths}
    skill = load_skill(source)
    assert next(file for file in skill.files if file.path.name == "preview.png") == SkillFile(
        PurePosixPath("assets/preview.png"), None, binary
    )
    shutil.rmtree(source)
    result = build_skill(skill, Target.PI)
    out = tmp_path / "out"
    tree = out / "pi" / "demo"
    write_build(result, out)
    assert {path.relative_to(tree).as_posix() for path in tree.rglob("*") if path.is_file()} == {
        *legal_paths,
        "SKILL.md",
        "assets/preview.png",
        "references/deep/note.md",
    }
    assert (tree / "assets/preview.png").read_bytes() == binary
    assert {path: (tree / path).read_bytes() for path in legal_paths} == legal
    assert any(item.rule_id == "skill.dev-only" for item in result.report.diagnostics)

    (tree / "stale.txt").write_text("from a previous build")
    write_build(result, out)
    assert not (tree / "stale.txt").exists()


def test_legacy_text_skill_file_builds() -> None:
    skill = load_skill(_DEMO)
    files = tuple(
        replace(file, raw=None) if file.text is not None else file for file in skill.files
    )
    assert (
        _files(build_skill(replace(skill, files=files), Target.PI))["COPYRIGHT.txt"]
        == (_DEMO / "COPYRIGHT.txt").read_bytes()
    )


def test_symlink_in_skill_is_never_read(tmp_path: Path) -> None:
    source = tmp_path / "demo"
    shutil.copytree(_DEMO, source)
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"outside the skill")
    image = source / "assets/preview.png"
    image.unlink()
    image.symlink_to(outside)
    skill = load_skill(source)
    assert next(file for file in skill.files if file.path.name == "preview.png") == SkillFile(
        PurePosixPath("assets/preview.png"), None
    )
    result = build_skill(skill, Target.PI)
    assert not result.ok and result.skills == ()
    assert any(item.rule_id == "build.unreadable-file" for item in result.report.diagnostics)
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path, target_is_directory=True)
    # A link above the skill is the caller's choice. The link inside it stays unread.
    assert load_skill(alias / "demo").files == skill.files


@pytest.mark.parametrize("path", ["../escape", "/escape", ".", "nested/../../escape", r"x\escape"])
def test_write_rejects_traversal(tmp_path: Path, path: str) -> None:
    result = build_skill(load_skill(_DEMO), Target.PI)
    (skill,) = result.skills
    forged = replace(skill, files=(BuiltFile(PurePosixPath(path), b"escape"),))
    out = tmp_path / "out"
    with pytest.raises(ValueError, match="unsafe output file path"):
        write_build(replace(result, skills=(forged,)), out)
    assert not out.exists()


def test_write_rejects_symlinked_output_target(tmp_path: Path) -> None:
    result = build_skill(load_skill(_DEMO), Target.PI)
    out = tmp_path / "out"
    out.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (out / "pi").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        write_build(result, out)
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("options", [[], ["--target", "all"]])
def test_cli_all_targets(tmp_path: Path, capsys, options: list[str]) -> None:
    out = tmp_path / "dist"
    assert run(["build", "--out", str(out), *options, str(_COLLECTION)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "WARN skill.self-reference" in captured.out
    assert "INFO skill.cross-skill-link" in captured.out
    assert {path.name for path in out.iterdir()} == {target.value for target in Target}
    for target in Target:
        for name in ("demo", "arena"):
            front, _ = _document((out / target.value / name / "SKILL.md").read_bytes())
            assert front["name"] == name


def test_cli_repeated_targets_and_json(tmp_path: Path, capsys) -> None:
    out = tmp_path / "dist"
    assert (
        run(
            [
                "build",
                str(_DEMO),
                "--out",
                str(out),
                "--target=pi",
                "--target",
                "codex",
                "--target=pi",
                "--format=json",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    diagnostics = json.loads(captured.out)["diagnostics"]
    assert {item["severity"] for item in diagnostics} == {"warn", "info"}
    assert all(item["skill"] == _DEMO.as_posix() for item in diagnostics)
    assert {path.name for path in out.iterdir()} == {"pi", "codex"}


def test_lint_error_refuses_entire_build(tmp_path: Path, capsys) -> None:
    broken = _FIXTURES / "lint-error" / "broken"
    result = build_collection([load_skill(_DEMO), load_skill(broken)], tuple(Target))
    assert not result.ok and result.skills == ()
    out = tmp_path / "dist"
    write_build(result, out)
    assert run(["build", "--out", str(out), str(_DEMO), str(broken)]) == 1
    assert "ERROR skill.name" in capsys.readouterr().out
    assert not out.exists()


def test_duplicate_names_refuse_entire_build(tmp_path: Path, capsys) -> None:
    duplicate = tmp_path / "demo"
    shutil.copytree(_DEMO, duplicate)
    out = tmp_path / "dist"
    assert run(["build", "--out", str(out), str(duplicate), str(_COLLECTION)]) == 1
    assert capsys.readouterr().out.count("ERROR build.duplicate-name") == 2
    assert not out.exists()


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ([str(_DEMO)], "usage: skillint build"),
        (["--out"], "usage: skillint build"),
        (["--out", "dist"], "usage: skillint build"),
        (["--out", "dist", "--target", "bogus", str(_DEMO)], "unknown target: bogus"),
        (["--out", "dist", "--format", "bogus", str(_DEMO)], "unknown format: bogus"),
        (["--out", "dist", str(_FIXTURES / "missing")], "path does not exist"),
        (["--out", "dist", str(_DEMO / "SKILL.md")], "path is not a directory"),
        (["--out", "dist", str(_DEMO / "assets")], "no skill directory"),
    ],
)
def test_cli_usage_errors(capsys, args: list[str], message: str) -> None:
    assert run(["build", *args]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert message in captured.err


def test_build_analyzes_each_skill_once_and_emits_diagnostics_once_across_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import skillint._rules as rules_mod

    original = rules_mod.analyze
    analyzed: list[str] = []

    def track(skill, **kwargs):
        analyzed.append(skill.directory_name)
        return original(skill, **kwargs)

    monkeypatch.setattr(rules_mod, "analyze", track)
    skills = [load_skill(_DEMO), load_skill(_ARENA)]
    one_target = build_collection(skills, [Target.PI])
    analyzed.clear()
    all_targets = build_collection(skills, tuple(Target))
    assert all_targets.ok
    assert sorted(analyzed) == ["arena", "demo"]
    found = all_targets.report.diagnostics
    assert len(found) == len(set(found))

    def portable(report):
        hosts = ("target.", "pi.", "claude-code.")
        return [item for item in report.diagnostics if not item.rule_id.startswith(hosts)]

    assert portable(all_targets.report) == portable(one_target.report)


def test_cli_rejects_output_overlapping_source_skill(tmp_path: Path, capsys) -> None:
    out = tmp_path / "dist"
    source = out / "pi" / "demo"
    shutil.copytree(_DEMO, source)
    assert run(["build", "--out", str(out), "--target", "pi", str(source)]) == 1
    captured = capsys.readouterr()
    assert "ERROR build.output" in captured.out
    assert "overlaps a source skill" in captured.out


def test_dev_only_symlink_is_omitted_without_failing_build(tmp_path: Path) -> None:
    source = tmp_path / "demo"
    shutil.copytree(_DEMO, source)
    outside = tmp_path / "outside.sh"
    outside.write_text("#!/bin/sh\necho hi\n")
    dev_link = source / "scripts" / "only-test.sh"
    dev_link.unlink()
    dev_link.symlink_to(outside)
    result = build_skill(load_skill(source), Target.PI)
    assert result.ok
    files = _files(result)
    assert "scripts/only-test.sh" not in files


@pytest.mark.parametrize(
    ("top_level", "meta_value", "expected"),
    [
        ("disable-model-invocation: true\n", "false", True),
        ("disable-model-invocation: false\n", "true", False),
        ("", "true", True),
        ("", "false", False),
    ],
    ids=["top-true-wins", "top-false-wins", "meta-true-lifted", "meta-false-lifted"],
)
@pytest.mark.parametrize("target", tuple(Target))
def test_disable_model_invocation_precedence_and_metadata_lift(
    tmp_path: Path,
    target: Target,
    top_level: str,
    meta_value: str,
    expected: bool,
) -> None:
    raw = tmp_path / "demo"
    raw.mkdir()
    (raw / "SKILL.md").write_text(
        f"---\nname: demo\ndescription: Build fixture.\n{top_level}metadata:\n"
        f"  disable-model-invocation: '{meta_value}'\n---\n# Demo\n"
    )
    files = _files(build_skill(load_skill(raw), target))
    front, _ = _document(files["SKILL.md"])
    assert "metadata" not in front
    if target in {Target.PI, Target.CLAUDE_CODE}:
        assert front.get("disable-model-invocation") is expected
    else:
        assert "disable-model-invocation" not in front


def test_publish_failure_restores_both_existing_skills(tmp_path: Path, monkeypatch) -> None:
    result = build_collection([load_skill(_DEMO), load_skill(_ARENA)], [Target.CODEX])
    assert result.ok
    out = tmp_path / "out"
    host = out / "codex"
    for name in ("demo", "arena"):
        (host / name).mkdir(parents=True)
        (host / name / "original").write_text(name)

    rename = Path.rename

    def fail_second_publish(source, destination):
        if destination == host / "arena" and source.parent.parent.name == "new":
            assert (host / "demo/SKILL.md").is_file()
            raise OSError("simulated publish failure")
        return rename(source, destination)

    monkeypatch.setattr(Path, "rename", fail_second_publish)
    with pytest.raises(OSError, match="simulated publish failure"):
        write_build(result, out)
    assert list(out.iterdir()) == [host]
    for name in ("demo", "arena"):
        original = host / name / "original"
        assert list(original.parent.iterdir()) == [original]
        assert original.read_text() == name


def _portable_skill(root: Path) -> Path:
    skill = root / "demo"
    (skill / "scripts").mkdir(parents=True)
    long_description = "Use when " + "drafting notes for a release " * 12 + "is the goal."
    (skill / "SKILL.md").write_text(
        "---\n"
        "metadata:\n"
        '  argument-hint: "[version]"\n'
        '  flag: "no"\n'
        '  "on": "1:30"\n'
        '  when: "2024-01-01"\n'
        f"description: {long_description}\n"
        "name: demo\n"
        "---\n# Demo\n\nRun `./scripts/run.sh` and read scripts/data.txt.\n"
    )
    script = skill / "scripts/run.sh"
    script.write_text("#!/bin/sh\necho hi\n")
    script.chmod(0o755)
    (skill / "scripts/data.txt").write_text("plain\n")
    return skill


def test_built_frontmatter_reads_the_same_with_a_yaml_1_1_parser(tmp_path: Path) -> None:
    skill = load_skill(_portable_skill(tmp_path))
    files = _files(build_skill(skill, Target.CLAUDE_CODE))
    text = files["SKILL.md"].decode()
    block = text.split("---\n")[1]
    older = YAML(typ="safe")
    older.version = (1, 1)
    front = older.load(block)
    assert front["metadata"] == {"flag": "no", "on": "1:30", "when": "2024-01-01"}
    assert front["argument-hint"] == "[version]"
    assert front == _document(files["SKILL.md"])[0]
    # One line per value, with the fields every host reads first.
    lines = block.splitlines()
    assert lines[0] == "name: demo"
    assert lines[1].startswith("description: Use when ") and lines[1].endswith("is the goal.")
    assert lines[2] == "metadata:"


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_build_keeps_the_executable_bit(tmp_path: Path) -> None:
    result = build_skill(load_skill(_portable_skill(tmp_path)), Target.PI)
    (built,) = result.skills
    assert {file.path.as_posix(): file.executable for file in built.files} == {
        "SKILL.md": False,
        "scripts/data.txt": False,
        "scripts/run.sh": True,
    }
    out = tmp_path / "out"
    write_build(result, out)
    assert os.access(out / "pi/demo/scripts/run.sh", os.X_OK)
    assert not os.access(out / "pi/demo/scripts/data.txt", os.X_OK)


def test_build_stops_on_a_target_error_for_a_selected_host(tmp_path: Path) -> None:
    skill = tmp_path / "demo"
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Use when testing how a build treats a bad host flag.\n"
        'metadata:\n  context: "inline"\n---\n# Demo\n\nBody.\n'
    )
    loaded = load_skill(skill)
    blocked = build_skill(loaded, Target.CLAUDE_CODE)
    assert not blocked.ok and blocked.skills == ()
    assert "claude-code.context" in {item.rule_id for item in blocked.report.diagnostics}
    # Pi never receives the key, so the same source builds for it.
    assert build_skill(loaded, Target.PI).ok
    assert build_skill(loaded, Target.CLAUDE_CODE, ignore=["claude-code.context"]).ok
