from pathlib import Path

import pytest

from skillint import Severity, lint_skill, load_skill, validate_collection, validate_skill
from skillint._rules import COLLECTION_RULES, VALIDATE_RULES

VALIDATE_FIXTURES = Path(__file__).parent / "validate-fixtures"
COLLECTION_FIXTURES = Path(__file__).parent / "collection-fixtures"


def _lines(report) -> list[str]:
    lines = []
    for item in report.diagnostics:
        location = item.path
        if item.line is not None:
            location = f"{location}:{item.line}"
            if item.column is not None:
                location = f"{location}:{item.column}"
        if location:
            lines.append(f"{item.severity.name} {item.rule_id} {location}")
        else:
            lines.append(f"{item.severity.name} {item.rule_id}")
    return lines


def _validate_cases() -> list[Path]:
    if not VALIDATE_FIXTURES.exists():
        return []
    return sorted(path for path in VALIDATE_FIXTURES.iterdir() if path.is_dir())


@pytest.mark.parametrize("case", _validate_cases(), ids=lambda path: path.name)
def test_validate_fixture(case: Path) -> None:
    skill_dirs = [path for path in case.iterdir() if path.is_dir()]
    assert len(skill_dirs) == 1
    report = validate_skill(load_skill(skill_dirs[0]))
    expected = (case / "expected").read_text().splitlines()
    assert _lines(report) == expected


def _collection_cases() -> list[Path]:
    if not COLLECTION_FIXTURES.exists():
        return []
    return sorted(path for path in COLLECTION_FIXTURES.iterdir() if path.is_dir())


def _collection_lines(report, case: Path) -> list[str]:
    lines = []
    for item in report.diagnostics:
        skill = Path(item.skill).resolve().relative_to(case.resolve()).as_posix()
        location = item.path
        if item.line is not None:
            location = f"{location}:{item.line}"
            if item.column is not None:
                location = f"{location}:{item.column}"
        lines.append(f"{item.severity.name} {item.rule_id} {skill} {location}".rstrip())
    return lines


@pytest.mark.parametrize("case", _collection_cases(), ids=lambda path: path.name)
def test_collection_fixture(case: Path) -> None:
    skills = tuple(load_skill(path.parent) for path in sorted(case.rglob("SKILL.md")))
    report = validate_collection(skills)
    expected = (case / "expected").read_text().splitlines()
    assert _collection_lines(report, case) == expected


def test_evals_reports_each_problem() -> None:
    skill = load_skill(VALIDATE_FIXTURES / "evals-problems" / "evals-problems")
    report = validate_skill(skill)
    assert [item.message for item in report.diagnostics] == [
        "evals/evals.json has 2 cases. Provide at least 3.",
        "evals/evals.json lists missing file 'references/gone.md'",
        "evals/evals.json skill_name 'other' must equal 'evals-problems'",
    ]


def test_skill_md_tokens_says_about_n_tokens() -> None:
    skill = load_skill(VALIDATE_FIXTURES / "skill-md-tokens" / "skill-md-tokens")
    report = validate_skill(skill)
    assert report.diagnostics[0].message == "SKILL.md body is about 5001 tokens"


def test_description_person_matches_capital_i() -> None:
    skill = load_skill(VALIDATE_FIXTURES / "description-person-first" / "description-person-first")
    report = validate_skill(skill)
    assert [item.message for item in report.diagnostics] == [
        "description uses 'I'. Write it in third person, such as 'Use when X'",
    ]


def test_description_person_matches_ill() -> None:
    skill = load_skill(VALIDATE_FIXTURES / "description-person-ill" / "description-person-ill")
    report = validate_skill(skill)
    assert [item.message for item in report.diagnostics] == [
        "description uses 'I'll'. Write it in third person, such as 'Use when X'",
    ]


def test_description_person_keeps_your_beside_apostrophes() -> None:
    skill = load_skill(
        VALIDATE_FIXTURES / "description-person-apostrophe" / "description-person-apostrophe"
    )
    report = validate_skill(skill)
    assert [item.message for item in report.diagnostics] == [
        "description uses 'your'. Write it in third person, such as 'Use when X'",
    ]


def test_validate_rules_never_use_error() -> None:
    errors = [
        rule.id for rule in (*VALIDATE_RULES, *COLLECTION_RULES) if rule.severity is Severity.ERROR
    ]
    assert errors == []


@pytest.mark.parametrize(
    ("ending", "embedded"),
    [
        ("\n", "\f"),
        ("\n", "\v"),
        ("\n", "\x1c\x1d\x1e\x85\u2028\u2029"),
        ("\r", ""),
        ("\r\n", ""),
    ],
    ids=["form-feed", "vertical-tab", "unicode-separators", "cr", "crlf"],
)
def test_commonmark_diagnostic_positions(tmp_path: Path, ending: str, embedded: str) -> None:
    root = tmp_path / "sample"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "run.py").write_text("pass\n")
    (root / "SKILL.md").write_bytes(
        ending.join(
            [
                "---",
                "name: sample",
                "description: Sample",
                "---",
                "# Sample",
                "",
                "[Note](note.md)",
                "",
            ]
        ).encode()
    )
    (root / "note.md").write_bytes(
        ending.join(
            [
                "# Note",
                "",
                f"Some{embedded} text.",
                "Use before 2025: [Broken](missing.md).",
                "Use after 2026.",
                r"Run scripts\run.py.",
                "",
            ]
        ).encode()
    )
    skill = load_skill(root)
    diagnostics = (*validate_skill(skill).diagnostics, *lint_skill(skill).diagnostics)
    rules = {"validate.time-sensitive", "skill.link-target", "skill.backslash-path"}

    assert {(d.rule_id, d.path, d.line, d.column) for d in diagnostics if d.rule_id in rules} == {
        ("validate.time-sensitive", "note.md", 4, 5),
        ("validate.time-sensitive", "note.md", 5, 5),
        ("skill.link-target", "note.md", 4, 27),
        ("skill.backslash-path", "note.md", 6, 5),
    }


def test_non_newline_separators_do_not_count_toward_length_limits(tmp_path: Path) -> None:
    root = tmp_path / "sample"
    root.mkdir()
    long_line = "word\f" * 501
    (root / "SKILL.md").write_text(
        f"---\nname: sample\ndescription: Sample\n---\n# Sample\n\n{long_line}\n\n[Note](note.md)\n"
    )
    (root / "note.md").write_text(f"# Note\n\n{long_line}\n")
    skill = load_skill(root)
    diagnostics = (*validate_skill(skill).diagnostics, *lint_skill(skill).diagnostics)

    assert not {d.rule_id for d in diagnostics} & {
        "skill.body-lines",
        "skill.text-lines",
        "validate.reference-toc",
    }


@pytest.mark.parametrize("ending", ["\n", "\r", "\r\n"], ids=["lf", "cr", "crlf"])
def test_script_dependency_positions_across_comments(tmp_path: Path, ending: str) -> None:
    root = tmp_path / "sample"
    (root / "scripts").mkdir(parents=True)
    (root / "SKILL.md").write_text(
        "---\nname: sample\ndescription: Sample\n---\n# Sample\n\nRun scripts/run.js and scripts/run.py.\n"
    )
    (root / "scripts" / "run.js").write_bytes(
        ending.join(["// comment", "/* block", "comment */", 'import "example-js";', ""]).encode()
    )
    (root / "scripts" / "run.py").write_bytes(
        ending.join(
            ["# /// script", '# dependencies = ["example_py"]', "# ///", "import example_py", ""]
        ).encode()
    )

    report = validate_skill(load_skill(root))

    assert [
        (d.path, d.line, d.column)
        for d in report.diagnostics
        if d.rule_id == "validate.script-dependencies"
    ] == [("scripts/run.js", 4, 9)]


@pytest.mark.parametrize(
    "pyproject",
    [
        "[project",
        "project = false",
        """
[project]
dependencies = "example-package"

[project.optional-dependencies]
feature = 42
other = [false]
""",
    ],
)
def test_invalid_pyproject_dependencies_do_not_document_imports(
    tmp_path: Path, pyproject: str
) -> None:
    (tmp_path / "SKILL.md").write_text(
        "---\nname: sample\ndescription: Sample skill\n---\n# Sample\n"
    )
    (tmp_path / "pyproject.toml").write_text(pyproject)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/run.py").write_text("import example_package\n")
    report = validate_skill(load_skill(tmp_path))
    assert [
        d.message for d in report.diagnostics if d.rule_id == "validate.script-dependencies"
    ] == ["imports 'example_package', which is not documented"]


def test_typescript_type_import_is_checked(tmp_path: Path) -> None:
    skill_dir = tmp_path / "ts-deps"
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: ts-deps\n"
        "description: Use when the user asks for a careful detailed edit of this skill.\n"
        "---\n# Check\n\nRun scripts/types.ts.\n"
    )
    (skill_dir / "scripts/types.ts").write_text('import type { Pad } from "pad-types";\n')
    report = validate_skill(load_skill(skill_dir))
    assert [
        (d.rule_id, d.path, d.line, d.column)
        for d in report.diagnostics
        if d.rule_id == "validate.script-dependencies"
    ] == [("validate.script-dependencies", "scripts/types.ts", 1, 27)]


def test_script_intent_cues_with_typescript_runners(tmp_path: Path) -> None:
    skill_dir = tmp_path / "ts-cues"
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: ts-cues\n"
        "description: Use when the user asks for a careful detailed edit of this skill.\n"
        "---\n# Check\n\nbun scripts/d.ts\ndeno scripts/e.ts\n"
    )
    (skill_dir / "scripts/d.ts").write_text("console.log('ok')\n")
    (skill_dir / "scripts/e.ts").write_text("console.log('ok')\n")
    report = validate_skill(load_skill(skill_dir))
    assert [d.rule_id for d in report.diagnostics if d.rule_id == "validate.script-intent"] == []
