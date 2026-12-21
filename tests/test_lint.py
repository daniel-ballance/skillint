import re
from pathlib import Path

import pytest

from skillint import lint_skill, load_skill
from skillint._rules import COLLECTION_RULES, RULES, VALIDATE_RULES, MarkdownRule

FIXTURES = Path(__file__).parent / "fixtures"
VALIDATE_FIXTURES = Path(__file__).parent / "validate-fixtures"
COLLECTION_FIXTURES = Path(__file__).parent / "collection-fixtures"


def _cases() -> list[Path]:
    return sorted(path for path in FIXTURES.iterdir() if path.is_dir())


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


@pytest.mark.parametrize("case", _cases(), ids=lambda path: path.name)
def test_fixture(case: Path) -> None:
    skill_dirs = [path for path in case.iterdir() if path.is_dir()]
    assert len(skill_dirs) == 1
    report = lint_skill(load_skill(skill_dirs[0]))
    expected = (case / "expected").read_text().splitlines()
    assert _lines(report) == expected


def test_every_rule_table_appears_in_a_fixture() -> None:
    lint_expected = _expected_text(FIXTURES)
    validate_expected = _expected_text(VALIDATE_FIXTURES)
    collection_expected = _expected_text(COLLECTION_FIXTURES)
    missing = [
        rule.id
        for rule in RULES
        if not isinstance(rule, MarkdownRule) and rule.id not in lint_expected
    ]
    missing.extend(rule.id for rule in VALIDATE_RULES if rule.id not in validate_expected)
    missing.extend(rule.id for rule in COLLECTION_RULES if rule.id not in collection_expected)
    assert missing == [], (
        f"Rules missing fixture coverage in tests/*fixtures/<case>/expected: {missing}"
    )


def _expected_text(root: Path) -> str:
    return "\n".join(path.read_text() for path in root.glob("*/expected"))


def test_readme_matches_the_rule_tables() -> None:
    from skillint import Target
    from skillint._judge import judge_rule_ids

    readme = (Path(__file__).parent.parent / "docs" / "reference.md").read_text()
    expected_severity = {
        rule.id: rule.severity.name
        for rule in (*RULES, *VALIDATE_RULES, *COLLECTION_RULES)
        if not isinstance(rule, MarkdownRule)
    }
    for rule_id in judge_rule_ids():
        expected_severity[rule_id] = "INFO"

    table_ids = set(expected_severity)
    named = set(re.findall(r"(?<![A-Za-z0-9.-])((?:skill|validate|judge)\.[a-z0-9-]+)", readme))
    assert sorted(table_ids - named) == [], (
        f"Rule IDs missing from docs/reference.md: {sorted(table_ids - named)}"
    )
    assert sorted(named - table_ids) == [], (
        f"Unknown rule IDs named in docs/reference.md: {sorted(named - table_ids)}"
    )

    documented_rows = dict(
        re.findall(
            r"^\|\s*`((?:skill|validate|judge)\.[a-z0-9-]+)`\s*\|\s*(ERROR|WARN|INFO)\s*\|",
            readme,
            flags=re.MULTILINE,
        )
    )
    assert set(documented_rows) == table_ids, (
        f"README rule table rows out of sync: missing={sorted(table_ids - set(documented_rows))}, "
        f"extra={sorted(set(documented_rows) - table_ids)}"
    )
    mismatched_severity = {
        rule_id: (documented_rows[rule_id], expected_severity[rule_id])
        for rule_id in sorted(table_ids)
        if documented_rows[rule_id] != expected_severity[rule_id]
    }
    assert mismatched_severity == {}, (
        f"README rule table severities disagree with rule tables (readme, code): "
        f"{mismatched_severity}"
    )

    from skillint._rules import BUILD_RULE_IDS, HOST_RULE_IDS

    undocumented = [
        rule_id for rule_id in (*HOST_RULE_IDS, *BUILD_RULE_IDS) if f"| `{rule_id}` |" not in readme
    ]
    assert undocumented == [], f"Rule IDs missing from docs/reference.md: {undocumented}"

    missing_targets = [target.value for target in Target if f"`{target.value}`" not in readme]
    assert missing_targets == [], f"Build targets missing from docs/reference.md: {missing_targets}"


def test_python_imports_connect_only_direct_siblings(tmp_path):
    from skillint import reference_graph

    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (tmp_path / "SKILL.md").write_text("Run scripts/main.py\n")
    (scripts / "main.py").write_text(
        "import helper as api\nfrom util import run\nfrom . import sibling\n"
        "import package.submodule\n# import unused\nraise RuntimeError()\n"
    )
    (scripts / "helper.py").write_text("from .nested import run\n")
    (scripts / "nested.py").write_text("import helper\n")
    (scripts / "test_only.py").write_text("import support\nimport helper\n")
    for name in ("util", "sibling", "unused", "package", "support"):
        (scripts / f"{name}.py").write_text("")
    (tmp_path / "helper.py").write_text("")
    graph = reference_graph(load_skill(tmp_path))
    assert {str(path): hops for path, hops in graph.hops.items()} == {
        "SKILL.md": 0,
        "scripts/main.py": 1,
        "scripts/helper.py": 2,
        "scripts/util.py": 2,
        "scripts/sibling.py": 2,
        "scripts/nested.py": 3,
    }
    assert {str(path) for path in graph.dev_only} == {"scripts/test_only.py", "scripts/support.py"}


def test_dev_only_typescript_files_and_helpers(tmp_path: Path) -> None:
    skill_dir = tmp_path / "ts-dev-only"
    scripts = skill_dir / "scripts"
    scripts.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: ts-dev-only\ndescription: Checks TypeScript development-only files.\n"
        "---\n# Check\n\nSee scripts/kept.test.ts and scripts/app.py.\n"
    )
    (scripts / "app.py").write_text("def app() -> None:\n    return None\n")
    (scripts / "kept.test.ts").write_text("export const kept = true;\n")
    (scripts / "sample.spec.ts").write_text("export const spec = true;\n")
    (scripts / "helper.ts").write_text("export function helper(v: unknown) { return v; }\n")
    (scripts / "check.test.ts").write_text(
        'import { app } from "./app.py";\nimport { helper } from "./helper.ts";\n'
        "export const check = helper(app);\n"
    )
    report = lint_skill(load_skill(skill_dir))
    assert _lines(report) == [
        "INFO skill.dev-only scripts/check.test.ts",
        "INFO skill.dev-only scripts/helper.ts",
        "INFO skill.dev-only scripts/sample.spec.ts",
    ]


def test_name_length_boundary_accepts_64_and_rejects_65(tmp_path: Path) -> None:
    ok_name = "a" * 64
    ok_dir = tmp_path / ok_name
    ok_dir.mkdir()
    (ok_dir / "SKILL.md").write_text(
        f"---\nname: {ok_name}\ndescription: Checks max name length.\n---\n# Ok\n"
    )
    ok_report = lint_skill(load_skill(ok_dir))
    assert not ok_report.diagnostics, (
        f"64-character skill name must be accepted: {ok_report.diagnostics}"
    )

    long_name = "a" * 65
    long_dir = tmp_path / long_name
    long_dir.mkdir()
    (long_dir / "SKILL.md").write_text(
        f"---\nname: {long_name}\ndescription: Checks overlong name.\n---\n# Long\n"
    )
    long_report = lint_skill(load_skill(long_dir))
    assert any(d.rule_id == "skill.name" for d in long_report.diagnostics), (
        "65-character skill name must be rejected"
    )


def test_hop_depth_boundary_allows_three_and_rejects_four(tmp_path: Path) -> None:
    skill_dir = tmp_path / "hop-boundary"
    refs = skill_dir / "references"
    refs.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: hop-boundary\ndescription: Checks hop limit.\n"
        "---\n# Start\n\nSee [one](references/one.md).\n"
    )
    (refs / "one.md").write_text("# One\n\nSee [two](two.md).\n")
    (refs / "two.md").write_text("# Two\n\nSee [three](three.md).\n")
    (refs / "three.md").write_text("# Three\n\nSee [four](four.md).\n")
    (refs / "four.md").write_text("# Four\n")
    report = lint_skill(load_skill(skill_dir))
    hop_paths = [d.path for d in report.diagnostics if d.rule_id == "skill.hop-depth"]
    assert hop_paths == ["references/four.md"], (
        f"hop depth 4 must be reported as skill.hop-depth; got {hop_paths}"
    )


def test_relative_from_import_reports_one_based_column() -> None:
    from skillint._python import PythonImport, python_imports

    assert python_imports("from . import helper\n") == (PythonImport("helper", 1, 15, True, 1),)
