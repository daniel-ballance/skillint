import json
from pathlib import Path

import pytest

from skillint import Target, build_skill, load_skill
from skillint.cli import run

ROOT = Path(__file__).parent
FIXTURES = ROOT / "fixtures"


def _skill(root: Path, name: str = "demo", description: str | None = None, body: str = "") -> Path:
    skill = root / name
    skill.mkdir(parents=True)
    text = description or "Use when checking how the linter treats files beside a skill."
    (skill / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {text}\n---\n# Demo\n\nBody text.\n{body}",
        encoding="utf-8",
    )
    return skill


def _rules(capsys, *args: str) -> tuple[int, list[str]]:
    code = run([*args, "--format=json"])
    return code, [item["rule_id"] for item in json.loads(capsys.readouterr().out)["diagnostics"]]


def test_ignore_drops_findings_counts_and_exit_code(tmp_path, capsys, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    skill = _skill(tmp_path, description="Use when writing notes \u2014 short ones.")
    assert _rules(capsys, "lint", str(skill)) == (1, ["skill.ascii"])
    assert _rules(capsys, "lint", "--ignore", "skill.ascii", str(skill)) == (0, [])
    assert run(["lint", "--summary", "--ignore=skill.*", str(skill)]) == 0
    assert capsys.readouterr().out == "Skills checked 1 | ERROR 0 | WARN 0 | INFO 0 | Shown 0\n"


def test_ignore_accepts_commas_and_patterns(tmp_path, capsys, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    skill = _skill(tmp_path, description="Notes \u2014 short.")
    code, rules = _rules(capsys, "validate", str(skill))
    assert code == 1 and {"skill.ascii", "validate.description-when"} <= set(rules)
    ignored = "skill.ascii,validate.description-*"
    assert _rules(capsys, "validate", "--ignore", ignored, str(skill)) == (0, [])


@pytest.mark.parametrize("pattern", ["skill.asci", "nothing.*", "SKILL.ASCII"])
def test_ignore_rejects_a_pattern_that_matches_no_rule(tmp_path, capsys, pattern) -> None:
    skill = _skill(tmp_path)
    assert run(["lint", "--ignore", pattern, str(skill)]) == 2
    assert f"--ignore: no rule matches {pattern!r}" in capsys.readouterr().err


def test_config_file_is_found_from_a_parent_directory(tmp_path, capsys, monkeypatch) -> None:
    first = _skill(tmp_path / "skills", "first", "Notes \u2014 one of two skills in a set.")
    _skill(tmp_path / "skills", "second", "Notes \u2014 two of two skills in a set.")
    (tmp_path / "skillint.toml").write_text(
        'ignore = ["validate.*"]\n\n[per-skill-ignores]\nfirst = ["skill.ascii"]\n'
    )
    monkeypatch.chdir(first)
    code = run(["validate", "--format=json", str(tmp_path / "skills")])
    found = json.loads(capsys.readouterr().out)["diagnostics"]
    assert code == 1
    assert [(Path(item["skill"]).name, item["rule_id"]) for item in found] == [
        ("second", "skill.ascii")
    ]


def test_pyproject_table_and_explicit_config(tmp_path, capsys, monkeypatch) -> None:
    skill = _skill(tmp_path, description="Notes \u2014 short ones for a quick test here.")
    (tmp_path / "pyproject.toml").write_text('[tool.skillint]\nignore = ["skill.ascii"]\n')
    monkeypatch.chdir(tmp_path)
    assert _rules(capsys, "lint", str(skill)) == (0, [])
    other = tmp_path / "other.toml"
    other.write_text("ignore = []\n")
    assert _rules(capsys, "lint", "--config", str(other), str(skill)) == (1, ["skill.ascii"])


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("ignore = 'skill.ascii'\n", "ignore must be a list of rule ids"),
        ("ignored = []\n", "unknown setting 'ignored'"),
        ("ignore = ['skill.nope']\n", "no rule matches 'skill.nope'"),
        ("ignore = [\n", "invalid TOML"),
        ("per-skill-ignores = []\n", "per-skill-ignores must be a table"),
    ],
)
def test_bad_config_is_a_usage_error(tmp_path, capsys, monkeypatch, text, message) -> None:
    skill = _skill(tmp_path)
    (tmp_path / "skillint.toml").write_text(text)
    monkeypatch.chdir(tmp_path)
    assert run(["lint", str(skill)]) == 2
    assert message in capsys.readouterr().err


def test_missing_config_and_foreign_pyproject(tmp_path, capsys, monkeypatch) -> None:
    skill = _skill(tmp_path)
    (tmp_path / "pyproject.toml").write_text("not toml at all [\n")
    monkeypatch.chdir(tmp_path)
    assert run(["lint", str(skill)]) == 0
    assert run(["lint", "--config", str(tmp_path / "absent.toml"), str(skill)]) == 2
    assert "config file does not exist" in capsys.readouterr().err


def test_build_honours_ignore_except_for_structural_rules(tmp_path, capsys, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    skill = _skill(tmp_path, description="Use when writing notes \u2014 short ones.")
    out = tmp_path / "dist"
    assert run(["build", "--out", str(out), "--target=pi", str(skill)]) == 1
    assert "skill.ascii" in capsys.readouterr().out and not out.exists()
    assert run(["build", "--out", str(out), "--target=pi", "--ignore=skill.ascii", str(skill)]) == 0
    built = (out / "pi/demo/SKILL.md").read_text(encoding="utf-8")
    assert "notes \u2014 short" in built

    loaded = load_skill(FIXTURES / "unknown-key" / "unknown-key")
    result = build_skill(loaded, Target.PI, ignore=["skill.*"])
    assert not result.ok
    assert [item.rule_id for item in result.report.diagnostics] == ["skill.unknown-key"]


def test_junk_files_are_not_skill_content(tmp_path, capsys) -> None:
    skill = _skill(tmp_path)
    for name in (".DS_Store", "Thumbs.db", ".gitignore", ".gitkeep", "scripts/__pycache__/x.pyc"):
        path = skill / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x00")
    (skill / ".git/objects").mkdir(parents=True)
    (skill / ".git/HEAD").write_text("ref: refs/heads/main\n")
    assert [file.path.as_posix() for file in load_skill(skill).files] == ["SKILL.md"]
    assert _rules(capsys, "lint", str(skill)) == (0, [])
    (skill / ".env.example").write_text("KEY=\n")
    assert _rules(capsys, "lint", str(skill))[1] == ["skill.unreachable", "skill.file-location"]


@pytest.mark.parametrize("name", ["LICENSE", "NOTICE", "NOTICE.md", "COPYRIGHT", "LICENSE.txt"])
def test_legal_root_names_ship_without_findings(tmp_path, capsys, name) -> None:
    skill = _skill(tmp_path)
    (skill / name).write_text("Terms.\n")
    assert _rules(capsys, "lint", str(skill)) == (0, [])
    (built,) = build_skill(load_skill(skill), Target.PI).skills
    assert name in {file.path.as_posix() for file in built.files}


def test_root_readme_is_dev_only_unless_the_skill_names_it(tmp_path, capsys) -> None:
    skill = _skill(tmp_path)
    (skill / "README.md").write_text("# Demo\n\nFor people reading the repository.\n")
    (skill / "CHANGELOG.md").write_text("# Changes\n\nNone yet.\n")
    code, rules = _rules(capsys, "lint", str(skill))
    assert (code, rules) == (0, ["skill.dev-only", "skill.dev-only"])
    (built,) = build_skill(load_skill(skill), Target.PI).skills
    assert {file.path.as_posix() for file in built.files} == {"SKILL.md"}

    named = _skill(tmp_path, "named", body="\nRead README.md first.\n")
    (named / "README.md").write_text("# Named\n\nMore detail.\n")
    assert _rules(capsys, "lint", str(named)) == (0, ["skill.file-location"])
