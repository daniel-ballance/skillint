import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from threading import Event
from types import FrameType

import pytest


@pytest.mark.parametrize(
    ("kind", "link"),
    [
        ("encode", "[Data](scripts/%7Edata.json)"),
        ("decode", "[Data](scripts/%7Edata.json) <https://example.com/%41b>"),
    ],
)
def test_reference_graph_handles_concurrent_first_links(
    tmp_path: Path, kind: str, link: str
) -> None:
    """Spawn a fresh free-threaded interpreter so earlier Markdown tests cannot warm the cache."""
    assert not sys._is_gil_enabled(), "mdurl race probe requires free-threaded Python (-X gil=0)"
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "~data.json").write_text("{}\n")
    (tmp_path / "SKILL.md").write_text(f"{link}\n")

    result = subprocess.run(
        [sys.executable, "-X", "gil=0", __file__, str(tmp_path), kind],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr


def _probe(root: Path, kind: str) -> None:
    from skillint import Edge, load_skill, reference_graph

    assert not sys._is_gil_enabled()
    skill = load_skill(root)
    ready = Event()
    release = Event()

    def pause_after_publish(frame: FrameType, event: str, _arg: object):
        if (
            frame.f_code.co_name != f"get_{kind}_cache"
            or frame.f_globals.get("__name__") != f"mdurl._{kind}"
        ):
            return None
        if event == "line" and (cache := frame.f_locals.get("cache")) == []:
            if frame.f_globals[f"{kind}_cache"].get(frame.f_locals["exclude"]) is cache:
                ready.set()
                assert release.wait(5), "second graph did not finish"
        return pause_after_publish

    def first_graph():
        sys.settrace(pause_after_publish)
        try:
            return reference_graph(skill)
        finally:
            sys.settrace(None)
            ready.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(first_graph)
        try:
            assert ready.wait(5), f"first graph did not reach the {kind} cache"
            second = reference_graph(skill)
        finally:
            release.set()
        expected = (Edge(PurePosixPath("SKILL.md"), PurePosixPath("scripts/~data.json")),)
        assert first.result().edges == second.edges == expected


if __name__ == "__main__":
    _probe(Path(sys.argv[1]), sys.argv[2])
