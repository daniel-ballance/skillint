from pathlib import Path

import pytest

from skillint import _markdown as markdown
from skillint import lint_skill, load_skill
from skillint._markdown import _batches, _Document, markdown_workers, worker_limit
from skillint._rules import check_skills


@pytest.fixture
def workers():
    before = worker_limit()
    yield markdown_workers
    markdown_workers(before)


def _skill(root: Path, name: str, documents: int) -> Path:
    skill = root / name
    (skill / "references").mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Use when checking parallel Markdown scans.\n---\n"
        "# Demo\n\nRead references/.\n"
    )
    filler = "Plain sentence that pads the document out.\n\n" * 250
    for number in range(documents):
        # Each document carries its own number of empty links, so a mix-up would show.
        links = "".join("[empty]()\n\n" for _ in range(number + 1))
        (skill / f"references/note-{number}.md").write_text(f"# Note {number}\n\n{links}{filler}")
    return skill


def _empty_links(report) -> dict[str, int]:
    found: dict[str, int] = {}
    for item in report.diagnostics:
        if item.rule_id == "markdown.MD042":
            found[item.path] = found.get(item.path, 0) + 1
    return found


def test_batches_balance_documents_and_respect_the_limit() -> None:
    documents = tuple(
        _Document(f"{n}.md", "x" * size, 0) for n, size in enumerate((90, 10, 50, 40))
    )
    assert _batches(documents, 1) == [documents]
    assert _batches(documents[:1], 8) == [documents[:1]]
    markdown_chars = markdown._BATCH_CHARS
    large = tuple(_Document(item.path, item.text * markdown_chars, 0) for item in documents)
    batches = _batches(large, 2)
    assert [[item.path for item in batch] for batch in batches] == [
        ["0.md", "1.md"],
        ["2.md", "3.md"],
    ]
    assert len(_batches(large, 8)) == 4


def test_one_skill_scans_the_same_across_several_workers(tmp_path, workers) -> None:
    skill = load_skill(_skill(tmp_path, "demo", 6))
    workers(1)
    serial = lint_skill(skill)
    assert _empty_links(serial) == {f"references/note-{n}.md": n + 1 for n in range(6)}
    assert workers(4) == 4
    assert lint_skill(skill) == serial
    assert len(markdown._POOL._children) > 1


def test_a_collection_checks_in_parallel_in_input_order(tmp_path, workers) -> None:
    skills = [load_skill(_skill(tmp_path, f"skill-{n}", n + 1)) for n in range(5)]
    workers(1)
    serial = check_skills(skills, validate=True, targets=(), available=frozenset())
    workers(3)
    parallel = check_skills(skills, validate=True, targets=(), available=frozenset())
    assert [report for report, _ in parallel] == [report for report, _ in serial]
    assert [len(_empty_links(report)) for report, _ in parallel] == [1, 2, 3, 4, 5]


def test_a_failed_batch_names_its_documents(tmp_path, workers, monkeypatch) -> None:
    skill = load_skill(_skill(tmp_path, "demo", 4))
    workers(2)
    real = markdown._POOL.exchange

    def flaky(request, timeout):
        if any(item.path.endswith("note-0.md") for item in request.documents):
            return None
        return real(request, timeout)

    monkeypatch.setattr(markdown._POOL, "exchange", flaky)
    report = lint_skill(skill)
    failed = sorted(
        item.path for item in report.diagnostics if item.rule_id == "skill.markdown-scan"
    )
    assert "references/note-0.md" in failed and 0 < len(failed) < 5
    assert set(_empty_links(report)) == {
        f"references/note-{n}.md" for n in range(4) if f"references/note-{n}.md" not in failed
    }
