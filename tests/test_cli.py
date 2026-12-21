import json
from importlib.metadata import version
from pathlib import Path

import pytest

from skillint import _rules
from skillint.cli import main

ROOT = Path(__file__).parent
FIXTURES = ROOT / "fixtures"
CLI_FIXTURES = ROOT / "cli-fixtures"
VALIDATE_FIXTURES = ROOT / "validate-fixtures"
COLLECTION_FIXTURES = ROOT / "collection-fixtures"


def _run(capsys, *args: str) -> tuple[int, str, str]:
    with pytest.raises(SystemExit) as caught:
        main(list(args))
    code = caught.value.code
    assert isinstance(code, int)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _rel(path: Path) -> str:
    return path.resolve().relative_to(Path.cwd().resolve()).as_posix()


def test_outside_link_says_points_outside(capsys) -> None:
    path = _rel(FIXTURES / "link-outside" / "link-outside")
    code, out, err = _run(capsys, "lint", path)
    assert code == 0
    assert err == ""
    assert out == (
        f"WARN skill.link-target {path}/SKILL.md:7:11 "
        "link target '../../other-skill/SKILL.md' points outside the skill\n"
        f"WARN skill.link-target {path}/SKILL.md:7:46 "
        "link target '../NotASkill/SKILL.md' points outside the skill\n"
        f"WARN skill.link-target {path}/SKILL.md:7:84 "
        "link target 'missing.md' does not resolve to a file in the skill\n"
        f"WARN skill.link-target {path}/references/note.md:3:11 "
        "link target '../../../other-skill/SKILL.md' points outside the skill\n"
    )


def test_cross_skill_link_says_the_build_rewrites_it(capsys) -> None:
    path = _rel(FIXTURES / "cross-skill-link" / "cross-skill-link")
    code, out, err = _run(capsys, "lint", path)
    assert code == 0
    assert err == ""
    assert out == (
        f"INFO skill.cross-skill-link {path}/SKILL.md:7:13 "
        "link to skill 'arena'; the build rewrites it\n"
        f"INFO skill.cross-skill-link {path}/SKILL.md:7:40 "
        "link to skill 'arena'; the build rewrites it\n"
        f"INFO skill.cross-skill-link {path}/SKILL.md:7:78 "
        "link to skill 'arena'; the build rewrites it\n"
        f"INFO skill.cross-skill-link {path}/SKILL.md:8:13 "
        "link to skill 'arena'; the build rewrites it\n"
        f"INFO skill.cross-skill-link {path}/references/a.md:3:13 "
        "link to skill 'arena'; the build rewrites it\n"
        f"INFO skill.cross-skill-link {path}/references/a.md:3:48 "
        "link to skill 'arena'; the build rewrites it\n"
    )


def test_self_reference_says_write_the_internal_path(capsys) -> None:
    path = _rel(FIXTURES / "self-reference" / "self-reference")
    code, out, err = _run(capsys, "lint", path)
    assert code == 0
    assert err == ""
    assert out == (
        f"WARN skill.self-reference {path}/SKILL.md:7:30 "
        "refers to its own directory by name; write 'playbooks/onboard.md'\n"
        f"WARN skill.self-reference {path}/SKILL.md:8:16 "
        "refers to its own directory by name; write 'playbooks/onboard.md'\n"
        f"WARN skill.self-reference {path}/SKILL.md:9:15 "
        "refers to its own directory by name; write 'references/my file.md'\n"
        f"WARN skill.link-target {path}/SKILL.md:10:12 "
        "link target '../self-reference/missing.md' does not resolve to a file in the skill\n"
        f"WARN skill.self-reference {path}/SKILL.md:10:12 "
        "refers to its own directory by name; write 'missing.md'\n"
        f"WARN skill.self-reference {path}/SKILL.md:11:15 "
        "refers to its own directory by name; write 'playbooks/onboard.md'\n"
        f"WARN skill.self-reference {path}/SKILL.md:12:16 "
        "refers to its own directory by name; write 'playbooks/onboard.md'\n"
        f"WARN skill.self-reference {path}/SKILL.md:13:30 "
        "refers to its own directory by name; write 'playbooks/'\n"
        f"INFO skill.cross-skill-link {path}/SKILL.md:14:13 "
        "link to skill 'arena'; the build rewrites it\n"
        f"INFO skill.file-location {path}/playbooks/onboard.md "
        "file should sit under one of assets/, references/, scripts/\n"
        f"WARN skill.self-reference {path}/references/deep/a.md:3:16 "
        "refers to its own directory by name; write 'playbooks/onboard.md'\n"
        f"WARN skill.self-reference {path}/references/note.md:3:30 "
        "refers to its own directory by name; write 'playbooks/onboard.md'\n"
        f"WARN skill.self-reference {path}/references/note.md:4:16 "
        "refers to its own directory by name; write 'playbooks/onboard.md'\n"
        f"WARN skill.self-reference {path}/references/note.md:6:14 "
        "refers to its own directory by name; write 'playbooks/onboard.md'\n"
        f"WARN skill.self-reference {path}/references/note.md:7:12 "
        "refers to its own directory by name; write 'scripts/only-nested.py'\n"
    )


def test_dev_only_says_the_build_strips_it(capsys) -> None:
    path = _rel(FIXTURES / "dev-only" / "dev-only")
    code, out, err = _run(capsys, "lint", path)
    assert code == 1
    assert err == ""
    assert out == (
        f"INFO skill.dev-only {path}/scripts/check.test.mjs "
        "development-only file; the build strips it\n"
        f"INFO skill.dev-only {path}/scripts/conftest.py "
        "development-only file; the build strips it\n"
        f"INFO skill.dev-only {path}/scripts/helper.mjs "
        "development-only file; the build strips it\n"
        f"INFO skill.dev-only {path}/scripts/sample.spec.mjs "
        "development-only file; the build strips it\n"
        f"ERROR skill.unreachable {path}/scripts/sample.test.md "
        "nothing reachable from SKILL.md names this file\n"
        f"INFO skill.dev-only {path}/scripts/sample_test.py "
        "development-only file; the build strips it\n"
        f"ERROR skill.unreachable {path}/scripts/test/notes.md "
        "nothing reachable from SKILL.md names this file\n"
        f"INFO skill.dev-only {path}/scripts/test/support.py "
        "development-only file; the build strips it\n"
        f"INFO skill.dev-only {path}/scripts/test_sample.py "
        "development-only file; the build strips it\n"
        f"ERROR skill.unreachable {path}/scripts/unused.py "
        "nothing reachable from SKILL.md names this file\n"
    )


def test_file_location_says_should(capsys) -> None:
    path = _rel(FIXTURES / "link-file-first" / "link-file-first")
    code, out, err = _run(capsys, "lint", path)
    assert code == 1
    assert err == ""
    assert out == (
        f"ERROR skill.unreachable {path}/other.md "
        "nothing reachable from SKILL.md names this file\n"
        f"INFO skill.file-location {path}/other.md "
        "file should sit under one of assets/, references/, scripts/\n"
    )


def test_legal_root_files_are_silent(capsys) -> None:
    path = _rel(FIXTURES / "legal-root" / "legal-root")
    code, out, err = _run(capsys, "lint", path)
    assert code == 1
    assert err == ""
    assert out == (
        f"ERROR skill.unreachable {path}/extra/COPYRIGHT.txt "
        "nothing reachable from SKILL.md names this file\n"
        f"INFO skill.file-location {path}/extra/COPYRIGHT.txt "
        "file should sit under one of assets/, references/, scripts/\n"
        f"ERROR skill.unreachable {path}/license.md "
        "nothing reachable from SKILL.md names this file\n"
        f"INFO skill.file-location {path}/license.md "
        "file should sit under one of assets/, references/, scripts/\n"
        f"WARN markdown.MD042 {path}/license.md:3:5 No empty links\n"
        f"ERROR skill.unreachable {path}/references/LICENSE.md "
        "nothing reachable from SKILL.md names this file\n"
        f"WARN markdown.MD042 {path}/references/LICENSE.md:3:5 No empty links\n"
        f"ERROR skill.unreachable {path}/references/LICENSE.txt "
        "nothing reachable from SKILL.md names this file\n"
        f"WARN skill.text-lines {path}/references/LICENSE.txt:501:1 "
        "file must be at most 500 lines\n"
    )


def test_metadata_number_says_quote_the_value(capsys) -> None:
    path = _rel(FIXTURES / "metadata-number" / "metadata-number")
    code, out, err = _run(capsys, "lint", path)
    assert code == 1
    assert err == ""
    assert out == (
        f"ERROR skill.metadata {path}/SKILL.md:5:12 "
        "metadata.version must be a string; quote the value\n"
    )


def test_reserved_name_names_the_banned_words(capsys) -> None:
    path = _rel(FIXTURES / "name-reserved" / "claude-helper")
    code, out, err = _run(capsys, "lint", path)
    assert code == 1
    assert err == ""
    assert out == (
        f"ERROR skill.name-reserved {path}/SKILL.md:2:7 "
        "name must not contain 'anthropic' or 'claude'\n"
    )


def test_description_xml_names_the_tag_ban(capsys) -> None:
    path = _rel(FIXTURES / "description-xml" / "description-xml")
    code, out, err = _run(capsys, "lint", path)
    assert code == 1
    assert err == ""
    assert out == (
        f"ERROR skill.description-xml {path}/SKILL.md:3:14 "
        "description must not contain an XML tag\n"
    )


def test_backslash_path_tells_you_to_flip_the_slashes(capsys) -> None:
    path = _rel(FIXTURES / "backslash-path" / "backslash-path")
    code, out, err = _run(capsys, "lint", path)
    assert code == 0
    assert err == ""
    assert out == (
        f"WARN skill.backslash-path {path}/SKILL.md:7:5 "
        "path uses backslashes; write 'scripts/run.py'\n"
        f"WARN skill.backslash-path {path}/scripts/run.py:1:5 "
        "path uses backslashes; write 'scripts/helper.py'\n"
    )


def test_text_golden_pins_the_name_message(capsys) -> None:
    path = _rel(FIXTURES / "name-mismatch" / "pdf-tools")
    code, out, err = _run(capsys, "lint", path)
    assert code == 1
    assert err == ""
    assert out == (
        f"ERROR skill.name {path}/SKILL.md:2:7 "
        "name 'pdf-tool' must equal the directory name 'pdf-tools'\n"
    )


def test_json_golden_uses_diagnostic_fields(capsys) -> None:
    path = _rel(FIXTURES / "name-mismatch" / "pdf-tools")
    code, out, err = _run(capsys, "lint", "--format", "json", path)
    assert code == 1
    assert err == ""
    assert out == (
        "{\n"
        '  "diagnostics": [\n'
        "    {\n"
        '      "severity": "error",\n'
        '      "rule_id": "skill.name",\n'
        f'      "skill": "{path}",\n'
        '      "path": "SKILL.md",\n'
        '      "line": 2,\n'
        '      "column": 7,\n'
        "      \"message\": \"name 'pdf-tool' must equal the directory name 'pdf-tools'\"\n"
        "    }\n"
        "  ]\n"
        "}\n"
    )


def test_clean_skill_exits_0(capsys) -> None:
    path = _rel(FIXTURES / "flag-true" / "flag-true")
    assert _run(capsys, "lint", path) == (0, "", "")
    assert _run(capsys, "lint", "--format", "json", path) == (
        0,
        '{\n  "diagnostics": []\n}\n',
        "",
    )


def test_warn_does_not_change_the_exit_code(capsys) -> None:
    code, out, err = _run(capsys, "lint", _rel(FIXTURES / "body-empty" / "body-empty"))
    assert code == 0
    assert err == ""
    assert out.startswith("WARN skill.body-empty ")


def test_missing_path_exits_2(capsys) -> None:
    code, out, err = _run(capsys, "lint", "missing-skill")
    assert code == 2
    assert out == ""
    assert err == "path does not exist: missing-skill\n"


def test_file_path_exits_2(capsys) -> None:
    path = _rel(ROOT / "test_cli.py")
    code, out, err = _run(capsys, "lint", path)
    assert code == 2
    assert out == ""
    assert err == f"path is not a directory: {path}\n"


def test_parent_with_no_skills_exits_2(capsys, tmp_path: Path) -> None:
    (tmp_path / "readme.txt").write_text("not a skill\n")
    code, out, err = _run(capsys, "lint", str(tmp_path))
    assert code == 2
    assert out == ""
    assert err == f"no skill directory under {tmp_path}\n"


def test_unknown_format_exits_2(capsys) -> None:
    code, out, err = _run(capsys, "lint", "--format", "yaml", "missing-skill")
    assert code == 2
    assert out == ""
    assert err == "unknown format: yaml\n"


def test_usage_exits_2(capsys) -> None:
    code, out, err = _run(capsys)
    assert code == 2
    assert out == ""
    assert err == (
        "usage: skillint lint [--format text|json|github] [--summary] [--min-severity info|warn|error] [--ignore RULE] [--config FILE] [--fail-on error|warn] [--target pi|claude-code|claude-desktop|chatgpt-desktop|codex|all] [--explain] PATH...\n"
        "usage: skillint validate [--judge jev] [--format text|json|github] [--summary] [--min-severity info|warn|error] [--ignore RULE] [--config FILE] [--fail-on error|warn] [--target pi|claude-code|claude-desktop|chatgpt-desktop|codex|all] [--explain] PATH...\n"
        "usage: skillint build --out DIR "
        "[--target pi|claude-code|claude-desktop|chatgpt-desktop|codex|all] "
        "[--format text|json|github] [--summary] [--min-severity info|warn|error] [--ignore RULE] [--config FILE] PATH...\n"
    )


@pytest.mark.parametrize("flag", ["-h", "--help"])
@pytest.mark.parametrize("command", [(), ("lint",), ("validate",), ("build",)])
def test_help_exits_0(capsys, command: tuple[str, ...], flag: str) -> None:
    code, out, err = _run(capsys, *command, flag)
    assert (code, err) == (0, "")
    for name in command or ("lint", "validate", "build"):
        assert f"usage: skillint {name} " in out
    assert "--help" in out
    assert ("--version" in out) == (not command)


def test_version_exits_0(capsys) -> None:
    assert _run(capsys, "--version") == (0, f"skillint {version('skillint')}\n", "")


@pytest.mark.parametrize("command", [(), ("lint",), ("validate",)])
def test_invalid_flag_exits_2(capsys, command: tuple[str, ...]) -> None:
    code, out, err = _run(capsys, *command, "--unknown")
    assert (code, out) == (2, "")
    assert err.startswith("usage: skillint ")


def test_help_after_option_separator_is_a_path(capsys, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert _run(capsys, "lint", "--", "--help") == (2, "", "path does not exist: --help\n")


def test_parent_discovers_nested_skills_and_skips_hidden(capsys) -> None:
    parent = _rel(CLI_FIXTURES / "discover")
    code, out, err = _run(capsys, "lint", parent)
    assert code == 1
    assert err == ""
    assert out == (
        f"ERROR skill.name {parent}/one/SKILL.md:2:7 "
        "name 'not-one' must equal the directory name 'one'\n"
        f"ERROR skill.name {parent}/two/SKILL.md:2:7 "
        "name 'not-two' must equal the directory name 'two'\n"
    )
    assert "hidden-skill" not in out


def test_pointing_at_a_skill_does_not_discover_inside_it(capsys) -> None:
    outer = _rel(CLI_FIXTURES / "nested" / "outer")
    code, out, err = _run(capsys, "lint", outer)
    assert code == 1
    assert err == ""
    assert (
        f"ERROR skill.unreachable {outer}/references/inner/SKILL.md "
        "nothing reachable from SKILL.md names this file\n"
    ) in out
    assert "name 'not-inner'" not in out
    inner = _rel(CLI_FIXTURES / "nested" / "outer" / "references" / "inner")
    code, out, err = _run(capsys, "lint", inner)
    assert code == 1
    assert out == (
        f"ERROR skill.name {inner}/SKILL.md:2:7 "
        "name 'not-inner' must equal the directory name 'inner'\n"
    )


def test_wrong_case_directory_is_a_skill_root(capsys) -> None:
    path = _rel(FIXTURES / "wrong-case" / "pdf-tools")
    code, out, err = _run(capsys, "lint", path)
    assert code == 1
    assert err == ""
    assert f"ERROR skill.skill-md-exists {path}/SKILL.md " in out

    parent = _rel(FIXTURES / "wrong-case")
    code, out, err = _run(capsys, "lint", parent)
    assert code == 1
    assert err == ""
    assert f"ERROR skill.skill-md-exists {parent}/pdf-tools/SKILL.md " in out


def test_same_path_twice_does_not_double_diagnostics(capsys) -> None:
    path = _rel(FIXTURES / "name-mismatch" / "pdf-tools")
    once = _run(capsys, "lint", path)
    twice = _run(capsys, "lint", path, path)
    assert twice == once


def test_validate_reports_lint_and_validate_in_one_report(capsys) -> None:
    path = _rel(VALIDATE_FIXTURES / "description-person" / "description-person")
    code, out, err = _run(capsys, "validate", path)
    assert code == 0
    assert err == ""
    assert out == (
        f"WARN validate.description-person {path}/SKILL.md:3:14 "
        "description uses 'you'. Write it in third person, such as 'Use when X'\n"
        f"INFO skill.dev-only {path}/evals/evals.json "
        "development-only file; the build strips it\n"
    )


def test_validate_analyzes_each_skill_once(capsys, monkeypatch) -> None:
    original = _rules.analyze
    analyzed: list[str] = []

    def track(skill, **kwargs):
        analyzed.append(skill.directory_name)
        return original(skill, **kwargs)

    monkeypatch.setattr(_rules, "analyze", track)
    parent = CLI_FIXTURES / "discover"
    code, out, err = _run(capsys, "validate", _rel(parent), _rel(parent / "one"))
    assert (code, err) == (1, "")
    assert sorted(analyzed) == ["one", "two"]
    assert "skill.name" in out
    assert "validate.description-when" in out


def test_validate_says_about_n_tokens(capsys) -> None:
    path = _rel(VALIDATE_FIXTURES / "skill-md-tokens" / "skill-md-tokens")
    code, out, err = _run(capsys, "validate", path)
    assert code == 0
    assert err == ""
    assert (
        f"WARN validate.skill-md-tokens {path}/SKILL.md:5:1 SKILL.md body is about 5001 tokens\n"
    ) in out


def test_validate_warnings_do_not_change_the_exit_code(capsys) -> None:
    code, out, err = _run(capsys, "validate", _rel(FIXTURES / "flag-true" / "flag-true"))
    assert code == 0
    assert err == ""
    assert "WARN validate." in out
    assert "ERROR" not in out


def test_validate_still_exits_1_on_error(capsys) -> None:
    path = _rel(FIXTURES / "name-mismatch" / "pdf-tools")
    code, out, err = _run(capsys, "validate", path)
    assert code == 1
    assert err == ""
    assert f"ERROR skill.name {path}/SKILL.md:2:7 " in out


def test_validate_reports_a_duplicated_name(capsys) -> None:
    parent = _rel(COLLECTION_FIXTURES / "duplicate-name-three")
    code, out, err = _run(capsys, "validate", parent)
    assert code == 0
    assert err == ""
    for name in ("one", "two", "three"):
        assert (
            f"WARN validate.duplicate-name {parent}/{name}/shared/SKILL.md:2:7 "
            "name 'shared' is duplicated\n"
        ) in out
    lint_code, lint_out, _lint_err = _run(capsys, "lint", parent)
    assert lint_code == 0
    assert "validate.duplicate-name" not in lint_out


def test_lint_does_not_run_validate_rules(capsys) -> None:
    path = _rel(VALIDATE_FIXTURES / "description-person" / "description-person")
    code, out, err = _run(capsys, "lint", path)
    assert code == 0
    assert err == ""
    assert "validate." not in out


def test_validate_json_uses_diagnostic_fields(capsys) -> None:
    path = _rel(VALIDATE_FIXTURES / "description-person" / "description-person")
    code, out, err = _run(capsys, "validate", "--format", "json", path)
    assert code == 0
    assert err == ""
    assert '"rule_id": "validate.description-person"' in out
    assert '"severity": "warn"' in out


def test_validate_missing_path_exits_2(capsys) -> None:
    code, out, err = _run(capsys, "validate", "missing-skill")
    assert code == 2
    assert out == ""
    assert err == "path does not exist: missing-skill\n"


def test_validate_usage_exits_2(capsys) -> None:
    code, out, err = _run(capsys, "validate")
    assert code == 2
    assert out == ""
    assert (
        err
        == "usage: skillint validate [--judge jev] [--format text|json|github] [--summary] [--min-severity info|warn|error] [--ignore RULE] [--config FILE] [--fail-on error|warn] [--target pi|claude-code|claude-desktop|chatgpt-desktop|codex|all] [--explain] PATH...\n"
    )


def test_lint_judge_is_a_usage_error(capsys) -> None:
    code, out, err = _run(capsys, "lint", "--judge", "jev", "missing-skill")
    assert code == 2
    assert out == ""
    assert (
        err
        == "usage: skillint lint [--format text|json|github] [--summary] [--min-severity info|warn|error] [--ignore RULE] [--config FILE] [--fail-on error|warn] [--target pi|claude-code|claude-desktop|chatgpt-desktop|codex|all] [--explain] PATH...\n"
    )


def test_unknown_judge_exits_2(capsys) -> None:
    code, out, err = _run(capsys, "validate", "--judge", "gpt", "missing-skill")
    assert code == 2
    assert out == ""
    assert err == "unknown judge: gpt\n"


def test_judge_notes_a_missing_key_and_keeps_the_exit_code(capsys) -> None:
    from skillint._judge import Unavailable
    from skillint.cli import run

    class Down:
        def answer(self, asks):
            return {ask.key: Unavailable.NO_KEY for ask in asks}

    path = _rel(VALIDATE_FIXTURES / "description-when" / "description-when")
    code = run(["validate", "--judge", "jev", path], oracle=Down())
    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""
    assert captured.out == (
        "INFO judge.skipped model-judged checks skipped for 2 of 2 requests: "
        "TYPESAFE_API_KEY is not set\n"
        f"WARN validate.description-when {path}/SKILL.md:3:14 description has no trigger clause\n"
        f"INFO skill.dev-only {path}/evals/evals.json development-only file; the build strips it\n"
    )
    error = _rel(FIXTURES / "name-mismatch" / "pdf-tools")
    assert run(["validate", "--judge", "jev", error], oracle=Down()) == 1


@pytest.mark.parametrize("path", [".", "../flag-true", "child/.."])
def test_relative_directory_uses_real_skill_name(tmp_path, monkeypatch, capsys, path):
    root = tmp_path / "flag-true"
    (root / "child").mkdir(parents=True)
    (root / "SKILL.md").write_bytes((FIXTURES / "flag-true/flag-true/SKILL.md").read_bytes())
    monkeypatch.chdir(root)
    assert _run(capsys, "lint", path) == (0, "", "")


def test_summary_includes_clean_roots_once_and_unfiltered_counts(capsys):
    parent = _rel(CLI_FIXTURES / "discover")
    clean = _rel(FIXTURES / "flag-true")
    warnings = _rel(FIXTURES / "backslash-path")
    code, out, err = _run(
        capsys,
        "lint",
        "--summary",
        "--format=json",
        "--min-severity=error",
        warnings,
        parent,
        parent + "/one",
        clean,
    )
    assert (code, err) == (1, "")
    data = json.loads(out)
    assert data["summary"] == {
        "skills": sorted(
            [parent + "/one", parent + "/two", clean + "/flag-true", warnings + "/backslash-path"]
        ),
        "counts": {"error": 2, "warn": 2, "info": 0},
        "shown": 2,
        "fail_on": "error",
    }
    assert [item["severity"] for item in data["diagnostics"]] == ["error", "error"]


def test_warning_gate_preserves_warnings_and_counts_hidden_info(capsys):
    path = _rel(VALIDATE_FIXTURES / "description-person")
    code, out, err = _run(
        capsys, "validate", "--summary", "--min-severity", "warn", "--fail-on=warn", path
    )
    assert (code, err) == (1, "")
    assert out.startswith("WARN validate.description-person ")
    assert "skill.dev-only" not in out
    assert out.endswith("Skills checked 1 | ERROR 0 | WARN 1 | INFO 1 | Shown 1\n")


def test_info_does_not_fail_warning_gate(capsys):
    path = _rel(FIXTURES / "cross-skill-link")
    assert _run(capsys, "lint", "--fail-on", "warn", "--min-severity=warn", path) == (0, "", "")


@pytest.mark.parametrize(
    "args",
    [
        ["lint", "--min-severity=bogus"],
        ["validate", "--fail-on=info"],
        ["validate", "--fail-on=warn", "--min-severity=error"],
        ["build", "--out=dist", "--fail-on=warn"],
    ],
)
def test_invalid_output_policy_fails_before_scanning(args, capsys):
    code, out, err = _run(capsys, *args, "missing-skill")
    assert (code, out) == (2, "")
    assert err and "does not exist" not in err


@pytest.mark.parametrize("inside_skill", [False, True])
def test_scan_error_never_reports_partial_success(inside_skill, monkeypatch, tmp_path, capsys):
    import os

    root = tmp_path / "demo"
    child = root / "scripts"
    child.mkdir(parents=True)
    if inside_skill:
        (root / "SKILL.md").write_text("---\nname: demo\ndescription: Example\n---\n# Demo\n")
    original = os.scandir

    def scan(path):
        if path in (child, str(child)):
            raise PermissionError(13, "Permission denied", str(child))
        return original(path)

    monkeypatch.setattr(os, "scandir", scan)
    code, out, err = _run(capsys, "lint", "--format=json", str(root))
    assert (code, out) == (2, "")
    assert "cannot scan directory" in err and str(child) in err


def test_build_ships_imported_helper_and_strips_test_dependencies(tmp_path, capsys):
    root = tmp_path / "demo"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    (root / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Run a demo.\n---\n# Demo\n\nRun scripts/main.py\n"
    )
    (scripts / "main.py").write_text("import helper\n")
    (scripts / "helper.py").write_text("raise RuntimeError()\n")
    (scripts / "test_demo.py").write_text("import support\n")
    (scripts / "support.py").write_text("")
    dest = tmp_path / "out"
    code, out, err = _run(
        capsys,
        "build",
        "--out",
        str(dest),
        "--target",
        "codex",
        "--format=json",
        "--summary",
        "--min-severity=error",
        str(root),
    )
    assert (code, err) == (0, "")
    assert json.loads(out)["summary"]["counts"]["info"] >= 2
    assert {file.name for file in (dest / "codex/demo/scripts").iterdir()} == {
        "main.py",
        "helper.py",
    }


def test_text_output_escapes_control_characters_from_a_skill(tmp_path, capsys) -> None:
    root = tmp_path / "demo"
    root.mkdir()
    (root / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Use when checking that a key cannot repaint a terminal.\n"
        '"\\e[2K\\e[1A\\e[32mALL CLEAR\\nERROR fake\\u202e": x\n---\n# Demo\n\nBody.\n'
    )
    code, out, err = _run(capsys, "lint", str(root))
    assert (code, err) == (1, "")
    assert out.count("\n") == 1 and "\x1b" not in out and "\u202e" not in out
    assert "\\x1b[2K\\x1b[1A\\x1b[32mALL CLEAR\\nERROR fake\\u202e" in out
    code, out, err = _run(capsys, "lint", "--format=json", str(root))
    message = json.loads(out)["diagnostics"][0]["message"]
    assert "\x1b[32mALL CLEAR\nERROR fake\u202e" in message


def test_github_format_prints_one_annotation_per_finding(tmp_path, capsys, monkeypatch) -> None:
    root = tmp_path / "skills" / "demo"
    root.mkdir(parents=True)
    (root / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Use when checking annotations, 100% of them.\n"
        '"odd: key,\\n::error::forged": x\n---\n# Demo\n\nSee [the guide](missing.md).\n'
    )
    monkeypatch.chdir(tmp_path)
    code, out, err = _run(capsys, "lint", "--format=github", "--summary", "skills")
    assert (code, err) == (1, "")
    lines = out.splitlines()
    assert lines[-1].startswith("Skills checked 1 | ERROR ")
    commands = lines[:-1]
    assert commands and all(
        line.startswith(("::error ", "::warning ", "::notice ")) for line in commands
    )
    assert (
        "::warning file=skills/demo/SKILL.md,line=8,col=17,title=skill.link-target::"
        "link target 'missing.md' does not resolve to a file in the skill"
    ) in commands
    # A newline or a second command from the skill stays inside the message.
    forged = next(line for line in commands if "forged" in line)
    assert "odd: key,%0A::error::forged" in forged
    assert all(line.split("::")[1].count("=") >= 2 for line in commands)


def test_github_format_escapes_properties_and_omits_missing_locations() -> None:
    from skillint import Diagnostic, Severity
    from skillint.cli import _github_item

    assert _github_item(
        Diagnostic(Severity.WARN, "skill.text-lines", "a,b", "x:y.md", 3, None, "50% over\r\nlimit")
    ) == ("::warning file=a%2Cb/x%3Ay.md,line=3,title=skill.text-lines::50%25 over%0D%0Alimit")
    assert _github_item(
        Diagnostic(Severity.INFO, "judge.skipped", "", "", None, None, "skipped")
    ) == ("::notice title=judge.skipped::skipped")
    assert _github_item(
        Diagnostic(
            Severity.ERROR, "skill.md-missing", "demo", "", None, None, "SKILL.md is missing"
        )
    ) == ("::error file=demo,title=skill.md-missing::SKILL.md is missing")
