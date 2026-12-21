import json

import pytest

from skillint import Target, build_collection, lint_skill, load_skill
from skillint.cli import run


def _skill(tmp_path, front="", body="Read the instructions.", name="sample"):
    root = tmp_path / name
    root.mkdir()
    (root / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Use when testing the projection of a skill for each host.\n"
        f"{front}---\n# Sample\n\n{body}\n"
    )
    return root


@pytest.mark.parametrize("command", ["lint", "validate"])
@pytest.mark.parametrize("target", list(Target))
def test_target_accepts_clean_source(command, target, tmp_path, capsys):
    path = _skill(tmp_path)
    assert run([command, "--target", target.value, "--format=json", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["diagnostics"] == []


@pytest.mark.parametrize("target", [Target.CLAUDE_DESKTOP, Target.CHATGPT_DESKTOP])
def test_upload_fallback_and_restriction_loss(tmp_path, target, capsys):
    path = _skill(
        tmp_path,
        "disable-model-invocation: true\n",
        "Read [guide](../other/references/guide.md) or [other](../other/SKILL.md).",
    )
    assert (
        run(
            [
                "lint",
                "--target",
                target.value,
                "--fail-on=warn",
                "--min-severity=warn",
                "--format=json",
                str(path),
            ]
        )
        == 1
    )
    findings = json.loads(capsys.readouterr().out)["diagnostics"]
    assert [(item["rule_id"], item["line"]) for item in findings] == [
        ("target.omitted", 4),
        ("target.link-detail", 8),
    ]
    assert all(item["message"].startswith(target.value) for item in findings)


@pytest.mark.parametrize("target", [Target.PI, Target.CLAUDE_CODE, Target.CODEX])
def test_link_keeps_fragment_only_with_sibling(tmp_path, target):
    path = _skill(tmp_path, body="Read [guide](../other/SKILL.md#section).")
    skill = load_skill(path)
    assert any(
        item.rule_id == "target.link-detail"
        for item in lint_skill(skill, targets=[target]).diagnostics
    )
    report = lint_skill(skill, targets=[target], available_skills=["other"])
    assert not any(item.rule_id == "target.link-detail" for item in report.diagnostics)


@pytest.mark.parametrize(
    ("metadata", "rule", "severity"),
    [
        ("user-invocable: 'no'", "target.boolean", "ERROR"),
        ("context: inline", "claude-code.context", "ERROR"),
        ("agent: Explore", "claude-code.agent", "WARN"),
        ("background: 'true'", "claude-code.background", "WARN"),
        ("effort: extreme", "claude-code.effort", "WARN"),
        ("shell: zsh", "claude-code.shell", "WARN"),
        (f"when_to_use: {'Use when asked. ' * 100}", "claude-code.listing", "WARN"),
        ("hooks: '[]'", "claude-code.hooks", "WARN"),
        ("hooks: 'not json'", "claude-code.hooks", "WARN"),
        ("""hooks: '{"Stop": [{}]}'""", "claude-code.hooks", "WARN"),
    ],
)
def test_claude_checks_only_for_claude_code(tmp_path, metadata, rule, severity):
    skill = load_skill(_skill(tmp_path, f"metadata:\n  {metadata}\n"))
    assert not lint_skill(skill).diagnostics
    assert not any(d.rule_id == rule for d in lint_skill(skill, targets=[Target.PI]).diagnostics)
    [finding] = lint_skill(skill, targets=[Target.CLAUDE_CODE]).diagnostics
    assert (finding.rule_id, finding.severity.name, finding.line) == (rule, severity, 5)


def test_top_level_precedence_and_cross_field_conflict(tmp_path):
    path = _skill(
        tmp_path,
        "disable-model-invocation: true\nmetadata:\n"
        "  disable-model-invocation: 'false'\n  user-invocable: 'false'\n",
    )
    [item] = lint_skill(load_skill(path), targets=[Target.CLAUDE_CODE]).diagnostics
    assert (item.rule_id, item.line) == ("claude-code.invocation", 7)
    doc = path / "SKILL.md"
    doc.write_text(doc.read_text().replace("invocation: true", "invocation: false"))
    assert not lint_skill(load_skill(path), targets=[Target.CLAUDE_CODE]).diagnostics


def test_shared_checks_are_emitted_once_and_top_level_errors_stay_portable(tmp_path, capsys):
    path = _skill(tmp_path, "metadata:\n  disable-model-invocation: 'yes'\n")
    assert (
        run(["validate", "--target=pi", "--target=all", "--target=pi", "--format=json", str(path)])
        == 1
    )
    data = json.loads(capsys.readouterr().out)
    [item] = [item for item in data["diagnostics"] if item["severity"] == "error"]
    assert item["rule_id"] == "target.boolean"
    assert item["message"].startswith("pi, claude-code:")
    doc = path / "SKILL.md"
    doc.write_text(doc.read_text().replace("metadata:\n  ", ""))
    [item] = lint_skill(load_skill(path), targets=[Target.PI]).diagnostics
    assert item.rule_id == "skill.disable-model-invocation"


def test_pi_ignores_allowed_tools(tmp_path):
    skill = load_skill(_skill(tmp_path, "allowed-tools: Bash\n"))
    [item] = lint_skill(skill, targets=[Target.PI]).diagnostics
    assert (item.rule_id, item.line) == ("pi.allowed-tools", 4)
    assert not lint_skill(skill, targets=[Target.CLAUDE_CODE]).diagnostics


def test_explained_targets_match_actual_build_for_each_file(tmp_path, capsys):
    root = _skill(tmp_path, body="Read assets/shared.png.")
    (root / "agents").mkdir()
    (root / "assets").mkdir()
    (root / "agents/openai.yaml").write_text("interface:\n  icon_small: ./assets/icon.svg\n")
    (root / "assets/icon.svg").write_text("<svg/>")
    (root / "assets/shared.png").write_bytes(b"\xff")
    (root / "test_sample.py").write_text("")
    assert run(["validate", "--explain", "--target=all", "--format=json", str(root)]) == 0
    files = json.loads(capsys.readouterr().out)["files"]
    assert len(files) == 5
    result = build_collection([load_skill(root)], list(Target))
    assert result.ok
    for variant in result.skills:
        assert {item["path"] for item in files if variant.target.value in item["targets"]} == {
            str(file.path) for file in variant.files
        }


def test_duplicate_targets_preserve_single_collection_analysis(tmp_path, monkeypatch, capsys):
    from skillint import _rules

    _skill(tmp_path, body="See [other](../other/SKILL.md#notes).")
    _skill(tmp_path, name="other")
    original = _rules.analyze
    calls = []

    def count(skill, **kwargs):
        calls.append(skill.directory_name)
        return original(skill, **kwargs)

    monkeypatch.setattr(_rules, "analyze", count)
    assert run(["lint", "--target=pi", "--target=pi", "--explain", str(tmp_path)]) == 0
    assert calls == ["other", "sample"]
    output = capsys.readouterr().out
    assert "target.link-detail" not in output
    assert output.count("[pi]") == 2


def test_newer_claude_code_keys_are_lifted_and_dropped_elsewhere(tmp_path):
    from skillint import build_skill

    root = tmp_path / "demo"
    root.mkdir()
    (root / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Use when checking which host keys a build lifts.\n"
        "metadata:\n  effort: high\n  when_to_use: Use for release notes.\n"
        '  background: "false"\n  paths: "src/**"\n  shell: bash\n  arguments: version\n'
        "  disallowed-tools: Bash\n  owner: docs\n---\n# Demo\n\nBody.\n"
    )
    skill = load_skill(root)

    def front(target):
        (built,) = build_skill(skill, target).skills
        text = next(file.data for file in built.files if file.path.name == "SKILL.md").decode()
        return text.split("---\n")[1]

    claude = front(Target.CLAUDE_CODE)
    for line in (
        "effort: high",
        "when_to_use: Use for release notes.",
        "background: false",
        "paths: src/**",
        "shell: bash",
        "arguments: version",
        "disallowed-tools: Bash",
    ):
        assert f"\n{line}\n" in claude
    assert "metadata:\n  owner: docs\n" in claude
    assert front(Target.CODEX).endswith("metadata:\n  owner: docs\n")

    (root / "SKILL.md").write_text((root / "SKILL.md").read_text().replace('"false"', '"no"'))
    report = lint_skill(load_skill(root), targets=[Target.CLAUDE_CODE])
    assert [item.rule_id for item in report.diagnostics if item.severity.name == "ERROR"] == [
        "target.boolean"
    ]


def test_documented_claude_code_values_pass(tmp_path):
    front = (
        'metadata:\n  context: fork\n  agent: Explore\n  background: "false"\n'
        "  effort: xhigh\n  shell: powershell\n  when_to_use: Use when the user asks for a report.\n"
    )
    report = lint_skill(load_skill(_skill(tmp_path, front=front)), targets=[Target.CLAUDE_CODE])
    assert [item.rule_id for item in report.diagnostics] == []
