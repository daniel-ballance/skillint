import json
from pathlib import Path

import pytest

from skillint import Target, build_collection, lint_skill, load_skill
from skillint.cli import run


@pytest.fixture
def demo(tmp_path: Path) -> Path:
    root = tmp_path / "demo"
    (root / "agents").mkdir(parents=True)
    (root / "assets").mkdir()
    (root / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Use when testing icons in a sample skill package.\n---\n"
        "# Demo\n\nSee assets/shared.png.\n"
    )
    (root / "assets/icon.svg").write_text("<svg/>")
    (root / "assets/shared.png").write_bytes(b"\xff")
    (root / "agents/openai.yaml").write_text(
        "interface:\n  icon_small: ./assets/icon.svg\n  icon_large: assets/shared.png\n"
        "  default_prompt: See assets/unused.png\npolicy:\n  allow_implicit_invocation: false\n"
    )
    return root


def test_manifest_is_recognized_without_a_target_and_other_files_stay_visible(demo):
    (demo / "assets/unused.png").write_bytes(b"")
    (demo / "agents/other.yaml").write_text("other: true")
    skill = load_skill(demo)

    def unreachable(codex):
        return {
            d.path
            for d in lint_skill(skill, codex=codex).diagnostics
            if d.rule_id == "skill.unreachable"
        }

    assert unreachable(True) == {"assets/unused.png", "agents/other.yaml"}
    assert unreachable(False) == unreachable(True)


@pytest.mark.parametrize("command", ["lint", "validate"])
def test_explain_host_and_shared_files(demo, capsys, command):
    assert run([command, "--target=codex", "--explain", "--format=json", str(demo)]) == 0
    result = json.loads(capsys.readouterr().out)
    files = {item["path"]: item for item in result["files"]}
    assert files["assets/icon.svg"]["chain"] == ["agents/openai.yaml", "assets/icon.svg"]
    assert files["assets/icon.svg"]["reason"] == "codex"
    assert files["assets/shared.png"]["chain"] == ["SKILL.md", "assets/shared.png"]
    assert files["agents/openai.yaml"]["reason"] == "codex"
    assert not any(d["path"] == "agents/openai.yaml" for d in result["diagnostics"])


@pytest.mark.parametrize(
    "value",
    [
        "../other.png",
        "/assets/icon.svg",
        "assets/../icon.svg",
        "false",
        "[]",
        "assets/missing.svg",
        "https://example.org/icon.png",
        "assets\\icon.svg",
    ],
)
def test_bad_icons_point_to_yaml_value_and_block_build(demo, value):
    (demo / "agents/openai.yaml").write_text(f"interface:\n  icon_large: {value}\n")
    result = build_collection([load_skill(demo)], tuple(Target))
    assert not result.ok and not result.skills
    icons = [d for d in result.report.diagnostics if d.rule_id == "codex.icon"]
    assert len(icons) == 1
    assert (icons[0].path, icons[0].line, icons[0].column) == ("agents/openai.yaml", 2, 15)


@pytest.mark.parametrize(
    "data",
    [
        b"\xff",
        b"[]",
        b"interface: [",
        b"interface: 3",
        b"interface: {}\ninterface: {}",
        b"policy:\n  allow_implicit_invocation: 'false'",
    ],
)
def test_bad_manifest_is_diagnostic(demo, data):
    (demo / "agents/openai.yaml").write_bytes(data)
    report = lint_skill(load_skill(demo), codex=True)
    assert any(d.rule_id == "codex.manifest" and d.line for d in report.diagnostics)


def test_symlink_is_not_an_icon(demo):
    icon = demo / "assets/icon.svg"
    icon.unlink()
    icon.symlink_to(demo / "assets/shared.png")
    report = lint_skill(load_skill(demo), codex=True)
    assert any(d.rule_id == "codex.icon" for d in report.diagnostics)


@pytest.mark.parametrize("shared_manifest", [True, False])
def test_projection_preserves_shared_files_and_raw_bytes(demo, shared_manifest):
    if shared_manifest:
        with (demo / "SKILL.md").open("a") as stream:
            stream.write("\nRead agents/openai.yaml.\n")
    result = build_collection([load_skill(demo)], tuple(Target))
    assert result.ok, result.report
    for variant in result.skills:
        files = {str(file.path): file.data for file in variant.files}
        assert files["assets/shared.png"] == b"\xff"
        included = variant.target is Target.CODEX or shared_manifest
        assert ("agents/openai.yaml" in files) == included
        assert ("assets/icon.svg" in files) == included
        if included:
            assert files["agents/openai.yaml"] == (demo / "agents/openai.yaml").read_bytes()


def test_explain_shortest_path_cycle_and_exclusions(demo, capsys):
    (demo / "agents/openai.yaml").unlink()
    (demo / "assets/icon.svg").unlink()
    (demo / "SKILL.md").write_text((demo / "SKILL.md").read_text() + "\nRead a.txt and b.txt.\n")
    (demo / "a.txt").write_text("b.txt")
    (demo / "b.txt").write_text("a.txt c.txt")
    (demo / "c.txt").write_text("")
    (demo / "test_demo.py").write_text("")
    (demo / "unused.txt").write_text("")
    (demo / "LICENSE.txt").write_text("")
    assert run(["lint", "--explain", str(demo)]) == 1
    out = capsys.readouterr().out
    assert f"FILE reachable {demo}/SKILL.md -> b.txt -> c.txt" in out
    assert f"FILE dev-only {demo}/test_demo.py" in out
    assert f"FILE unreachable {demo}/unused.txt" in out
    assert f"FILE legal {demo}/LICENSE.txt" in out


def test_bare_assets_directory_name_is_rejected_as_icon_path(demo) -> None:
    (demo / "agents/openai.yaml").write_text(
        'interface:\n  icon_small: "assets"\n', encoding="utf-8"
    )
    report = lint_skill(load_skill(demo), codex=True)
    assert [d.message for d in report.diagnostics if d.rule_id == "codex.icon"] == [
        "interface.icon_small must name a skill-relative file under assets/"
    ]
