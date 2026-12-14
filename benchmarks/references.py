"""Run with uv run python benchmarks/references.py from the project root."""

from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from skillint import load_skill, reference_graph


def main() -> None:
    with TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "SKILL.md").write_text("Read references/\n")
        notes = root / "references"
        notes.mkdir()
        for count in range(1, 201):
            (notes / f"{count - 1}.md").write_text("# Note\n\nShort note.\n")
            if count not in (25, 50, 100, 200):
                continue
            skill = load_skill(root)
            times = []
            for _ in range(3):
                start = perf_counter()
                graph = reference_graph(skill)
                times.append(perf_counter() - start)
                assert len(graph.edges) == count
                assert len(graph.hops) == count + 1
            print(f"{count:3} files  {median(times) * 1000:6.1f} ms")


if __name__ == "__main__":
    main()
