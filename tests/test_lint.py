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
