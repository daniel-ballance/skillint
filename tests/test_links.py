import pickle
from dataclasses import replace
from pathlib import Path, PurePosixPath

import markdown_it
import pytest

from skillint import Edge, _rules, lint_skill, load_skill, reference_graph, validate_skill
from skillint._links import (
    BrokenLink,
    CrossSkillLink,
    DirectoryLink,
    FileLink,
    OutsideLink,
    classify_link,
    link_targets,
)

_ROOT = PurePosixPath("SKILL.md")
_NESTED = PurePosixPath("references/req.md")


def test_file_reading_wins_over_a_different_self_file() -> None:
    files = {PurePosixPath("myskill/scripts/run.py"), PurePosixPath("scripts/run.py")}
    classified = classify_link(_NESTED, "../myskill/scripts/run.py", "myskill", files)
    assert classified == (FileLink(PurePosixPath("myskill/scripts/run.py")), "scripts/run.py")


def test_self_file_wins_over_a_different_directory() -> None:
    files = {PurePosixPath("myskill/scripts/run.py"), PurePosixPath("scripts")}
    classified = classify_link(_NESTED, "../myskill/scripts", "myskill", files)
    assert classified == (FileLink(PurePosixPath("scripts")), "scripts")


def test_directory_when_no_file_or_self_file_resolves() -> None:
    classified = classify_link(_ROOT, "scripts/", "myskill", {PurePosixPath("scripts/run.py")})
    assert classified == (DirectoryLink(PurePosixPath("scripts")), None)


def test_self_directory_when_the_self_path_is_not_a_file() -> None:
    classified = classify_link(
        _ROOT,
        "../myskill/scripts/",
        "myskill",
        {PurePosixPath("scripts/run.py")},
    )
    assert classified == (DirectoryLink(PurePosixPath("scripts")), "scripts/")


def test_cross_skill_when_the_file_reading_does_not_resolve() -> None:
    classified = classify_link(
        _NESTED,
        "../example-mode/SKILL.md",
        "myskill",
        {PurePosixPath("SKILL.md"), PurePosixPath("references/req.md")},
    )
    assert classified == (CrossSkillLink("example-mode", _ROOT), None)


def test_unresolved_self_link_is_broken_not_outside() -> None:
    classified = classify_link(
        _ROOT, "../myskill/missing.md", "myskill", {PurePosixPath("SKILL.md")}
    )
    assert classified == (BrokenLink(), "missing.md")


def test_two_levels_up_is_outside_not_cross_skill() -> None:
    classified = classify_link(_ROOT, "../../other-skill/SKILL.md", "myskill", frozenset())
    assert classified == (OutsideLink(), None)


def test_each_rule_run_builds_once_and_parses_each_markdown_file_once(
    monkeypatch, tmp_path: Path
) -> None:
    root = tmp_path / "demo"
    _write_skill(root)
    skill = load_skill(root)
    builds = []
    parses = []
    original_build = _rules.analyze
    original_parse = markdown_it.MarkdownIt.parse

    def counted_build(skill):
        builds.append(skill)
        return original_build(skill)

    def counted_parse(self, src: str, *args, **kwargs):
        parses.append(src)
        return original_parse(self, src, *args, **kwargs)

    monkeypatch.setattr(_rules, "analyze", counted_build)
    monkeypatch.setattr(markdown_it.MarkdownIt, "parse", counted_parse)
    expected_texts = ["\nSee [note](references/note.md).\n", "# Note\n"]
    for run in (lint_skill, validate_skill):
        builds.clear()
        parses.clear()
        run(skill)
        assert builds == [skill]
        assert sorted(parses) == sorted(expected_texts)


def test_reloaded_skill_does_not_reuse_the_previous_graph(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    _write_skill(root)
    assert PurePosixPath("references/note.md") in reference_graph(load_skill(root)).hops
    (root / "SKILL.md").write_text(
        "---\nname: demo\ndescription: when the user asks\n---\n\nNo links.\n"
    )
    assert PurePosixPath("references/note.md") not in reference_graph(load_skill(root)).hops


def test_edges_keep_the_first_occurrence_of_each_pair(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    _write_skill(root)
    (root / "scripts" / "data.json").write_text("{}\n")
    with (root / "SKILL.md").open("a") as doc:
        doc.write("Run [the script](scripts/run.py) or browse [scripts](scripts/).\n")

    graph = reference_graph(load_skill(root))

    assert graph.edges == (
        Edge(_ROOT, PurePosixPath("references/note.md")),
        Edge(_ROOT, PurePosixPath("scripts/run.py")),
        Edge(_ROOT, PurePosixPath("scripts/data.json")),
    )


def test_hops_are_read_only_and_lint_is_unchanged(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    _write_skill(root)
    (root / "references" / "note.md").write_text("Run [the script](../scripts/run.py).\n")
    skill = load_skill(root)
    baseline = lint_skill(skill)
    graph = reference_graph(skill)
    script = PurePosixPath("scripts/run.py")

    with pytest.raises(TypeError):
        _assign_item(graph.hops, script, 99)

    assert graph.hops[script] == 2
    assert lint_skill(skill) == baseline
    assert reference_graph(skill) == graph


def test_reference_graph_keeps_value_semantics(tmp_path: Path) -> None:
    root = tmp_path / "demo"
    _write_skill(root)
    graph = reference_graph(load_skill(root))
    hops = dict(graph.hops)
    copy = replace(graph, hops=hops)
    hops.clear()
    restored = pickle.loads(pickle.dumps(graph))

    assert copy == restored == graph
    assert hash(copy) == hash(restored) == hash(graph)
    assert repr(copy) == repr(restored) == repr(graph)


def test_lint_reports_only_the_current_skills_broken_links(tmp_path: Path) -> None:
    for name, link in (("a-skill", "#anchor"), ("b-skill", "missing.md")):
        root = tmp_path / name
        root.mkdir()
        (root / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: when the user asks\n---\n\n[Link]({link})\n"
        )
    a = load_skill(tmp_path / "a-skill")
    b = load_skill(tmp_path / "b-skill")
    baseline = lint_skill(a)
    assert not any(item.rule_id == "skill.link-target" for item in baseline.diagnostics)
    assert [
        item.message for item in lint_skill(b).diagnostics if item.rule_id == "skill.link-target"
    ] == ["link target 'missing.md' does not resolve to a file in the skill"]
    assert lint_skill(a) == baseline


def _write_skill(root: Path) -> None:
    root.mkdir()
    (root / "SKILL.md").write_text(
        "---\nname: demo\ndescription: when the user asks\n---\n\nSee [note](references/note.md).\n"
    )
    (root / "references").mkdir()
    (root / "references" / "note.md").write_text("# Note\n")
    (root / "scripts").mkdir()
    (root / "scripts" / "run.py").write_text("print(1)\n")


def _assign_item(mapping, key, value) -> None:
    mapping[key] = value


def test_frozen_map_is_a_read_only_value() -> None:
    from skillint._model import FrozenMap

    one = FrozenMap({"a": 1, "b": 2})
    assert one == FrozenMap([("b", 2), ("a", 1)]) == {"a": 1, "b": 2}
    assert hash(one) == hash(FrozenMap({"b": 2, "a": 1}))
    assert one != FrozenMap({"a": 1}) and len(one) == 2 and list(one) == ["a", "b"]
    assert pickle.loads(pickle.dumps(one)) == one and repr(one) == "FrozenMap({'a': 1, 'b': 2})"
    with pytest.raises(TypeError):
        _assign_item(one, "c", 3)
    with pytest.raises(AttributeError):
        setattr(one, "_items", {})
    source = {"a": 1}
    copy = FrozenMap(source)
    source["a"] = 2
    assert copy["a"] == 1


def test_link_targets_fallback_uses_paragraph_start_line() -> None:
    targets = link_targets(
        markdown_it.MarkdownIt(),
        "Line 1\n[Note](references/note.md#sec)\nLine 3\n",
    )
    assert len(targets) == 1
    assert targets[0].path == "references/note.md"
    assert (targets[0].line, targets[0].column) == (1, None)
