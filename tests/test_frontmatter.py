from pathlib import Path

import pytest

from skillint import lint_skill, load_skill


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        ('description: "123"\n', "123"),
        ('description: ""\n', ""),
        ("description: 123\n", None),
        ("description: true\n", None),
        ("description: null\n", None),
        ("description: {text: value}\n", None),
        ("description: [value]\n", None),
        ("", None),
    ],
    ids=["string", "empty", "number", "bool", "null", "mapping", "sequence", "absent"],
)
def test_frontmatter_text(tmp_path: Path, field: str, expected: str | None) -> None:
    (tmp_path / "SKILL.md").write_text(f"---\nname: sample\n{field}---\n# Sample\n")
    skill = load_skill(tmp_path)

    text = skill.frontmatter_text("description")

    if expected is None:
        assert text is None
    else:
        assert text is not None
        assert (text.value, text.line, text.column) == (expected, 3, 14)


@pytest.mark.parametrize(
    ("frontmatter", "rule_id", "message", "line", "column"),
    [
        (
            "base: &b {description: '<tag>'}\n<<: *b\n",
            "skill.description-xml",
            "description must not contain an XML tag",
            4,
            1,
        ),
        (
            "base: &b {description: 42}\n<<: [*b, {description: ignored}]\n",
            "skill.description",
            "description must be a string",
            4,
            1,
        ),
        (
            "base: &b {flag: true}\nmetadata: {<<: *b}\ndescription: Sample\n",
            "skill.metadata",
            "metadata.flag must be a string, not a boolean",
            4,
            12,
        ),
        (
            "<<: {description: inherited}\ndescription: 42\n",
            "skill.description",
            "description must be a string",
            4,
            14,
        ),
    ],
    ids=["inherited-text", "merge-sequence", "nested-merge", "explicit-override"],
)
def test_yaml_merge_positions(
    tmp_path: Path, frontmatter: str, rule_id: str, message: str, line: int, column: int
) -> None:
    root = tmp_path / "sample"
    root.mkdir()
    (root / "SKILL.md").write_text(f"---\nname: sample\n{frontmatter}---\n# Sample\n")

    report = lint_skill(load_skill(root))

    assert [(d.message, d.line, d.column) for d in report.diagnostics if d.rule_id == rule_id] == [
        (message, line, column)
    ]


@pytest.mark.parametrize(
    "value",
    ["!!omap [a: 1]", "!!pairs [a: 1]", "!!set {a: null}", "!custom {a: value}", "!custom [a]"],
)
@pytest.mark.parametrize("field", ["description", "name", "metadata"])
def test_tagged_collection_wrong_type(tmp_path: Path, value: str, field: str) -> None:
    root = tmp_path / "sample"
    root.mkdir()
    defaults = {"name": "sample", "description": "Sample skill"}
    defaults.pop(field, None)
    frontmatter = "".join(f"{key}: {item}\n" for key, item in defaults.items())
    (root / "SKILL.md").write_text(f"---\n{field}: {value}\n{frontmatter}---\n# Sample\n")

    report = lint_skill(load_skill(root))

    expected = "mapping" if field == "metadata" else "string"
    assert [
        (d.message, d.line, d.column) for d in report.diagnostics if d.rule_id == f"skill.{field}"
    ] == [(f"{field} must be a {expected}", 2, len(field) + 3)]


@pytest.mark.parametrize("value", ["!!int invalid", "!!bool nope", "!!omap [a: 1, a: 2]"])
def test_invalid_yaml_tag_reports_frontmatter_error(tmp_path: Path, value: str) -> None:
    root = tmp_path / "sample"
    root.mkdir()
    (root / "SKILL.md").write_text(f"---\nname: sample\ndescription: {value}\n---\n# Sample\n")

    report = lint_skill(load_skill(root))

    assert [d.message for d in report.diagnostics if d.rule_id == "skill.frontmatter"] == [
        "frontmatter YAML is invalid"
    ]


def test_recursive_yaml_alias_reports_wrong_type(tmp_path: Path) -> None:
    root = tmp_path / "sample"
    root.mkdir()
    frontmatter = "&root {name: sample, description: Sample, metadata: {again: *root}}"
    (root / "SKILL.md").write_text(f"---\n{frontmatter}\n---\n# Sample\n")

    report = lint_skill(load_skill(root))

    assert [
        (d.message, d.line, d.column) for d in report.diagnostics if d.rule_id == "skill.metadata"
    ] == [("metadata.again must be a string, not a mapping", 2, 1)]


def test_utf8_bom_is_accepted(tmp_path: Path) -> None:
    root = tmp_path / "sample"
    root.mkdir()
    (root / "SKILL.md").write_bytes(
        b"\xef\xbb\xbf---\nname: sample\ndescription: Sample\n---\n# Sample\n"
    )

    assert lint_skill(load_skill(root)).diagnostics == ()


def test_utf8_bom_does_not_change_diagnostic_positions(tmp_path: Path) -> None:
    root = tmp_path / "sample"
    root.mkdir()
    skill_md = root / "SKILL.md"
    reference = root / "note.md"
    text = b"---\nname: wrong\ndescription: Sample\n---\n# Sample\n\n[Note](note.md)\n"
    linked_text = b"[Broken](missing.md)\n"
    skill_md.write_bytes(text)
    reference.write_bytes(linked_text)
    expected = lint_skill(load_skill(root)).diagnostics
    assert ("skill.name", 2, 7) in {(d.rule_id, d.line, d.column) for d in expected}
    assert ("skill.link-target", 1, 10) in {(d.rule_id, d.line, d.column) for d in expected}

    skill_md.write_bytes(b"\xef\xbb\xbf" + text)
    reference.write_bytes(b"\xef\xbb\xbf" + linked_text)

    assert lint_skill(load_skill(root)).diagnostics == expected
