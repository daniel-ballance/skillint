import json
import os
from pathlib import Path

import pytest

from skillint import Target, build_skill, lint_skill, load_skill, write_build
from skillint.cli import run

pytestmark = pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")


def _skill(root: Path, name: str) -> Path:
    skill = root / name
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Use when checking how links to {name} are found.\n"
        "---\n# Demo\n\nBody text.\n"
    )
    return skill


def _checked(capsys, *args: str) -> tuple[int, list[str], str]:
    code = run([*args, "--format=json", "--summary"])
    captured = capsys.readouterr()
    return code, json.loads(captured.out)["summary"]["skills"], captured.err


def test_a_symlinked_parent_directory_is_accepted(tmp_path, capsys) -> None:
    _skill(tmp_path / "real/skills", "alpha")
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    collection = tmp_path / "link/skills"
    assert _checked(capsys, "lint", str(collection)) == (0, [f"{collection.as_posix()}/alpha"], "")


def test_a_symlinked_skill_is_checked_under_the_name_of_its_link(tmp_path, capsys) -> None:
    _skill(tmp_path / "skills", "alpha")
    _skill(tmp_path / "elsewhere", "gamma")
    link = tmp_path / "skills/gamma"
    link.symlink_to(tmp_path / "elsewhere/gamma", target_is_directory=True)
    code, skills, err = _checked(capsys, "lint", str(tmp_path / "skills"))
    assert (code, err) == (0, "")
    assert [Path(item).name for item in skills] == ["alpha", "gamma"]
    assert load_skill(link).directory_name == "gamma"

    renamed = tmp_path / "skills/delta"
    renamed.symlink_to(tmp_path / "elsewhere/gamma", target_is_directory=True)
    assert load_skill(renamed).directory_name == "delta"
    assert run(["lint", str(renamed)]) == 1
    assert "must equal the directory name 'delta'" in capsys.readouterr().out


def test_a_symlinked_directory_that_is_not_a_skill_is_skipped_with_a_note(tmp_path, capsys) -> None:
    _skill(tmp_path / "skills", "alpha")
    _skill(tmp_path / "outside/nested", "hidden")
    link = tmp_path / "skills/more"
    link.symlink_to(tmp_path / "outside", target_is_directory=True)
    (tmp_path / "skills/loop").symlink_to(tmp_path / "skills", target_is_directory=True)
    code, skills, err = _checked(capsys, "lint", str(tmp_path / "skills"))
    assert code == 0
    assert [Path(item).name for item in skills] == ["alpha"]
    assert f"note: skipped symlinked directory {link}: not a skill" in err
    assert "loop" in err


def test_the_same_skill_through_two_links_is_checked_once(tmp_path, capsys) -> None:
    real = _skill(tmp_path / "elsewhere", "gamma")
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills/gamma").symlink_to(real, target_is_directory=True)
    code, skills, _ = _checked(capsys, "lint", str(tmp_path / "skills"), str(real))
    assert code == 0 and len(skills) == 1


def test_build_writes_below_a_symlinked_output_directory(tmp_path) -> None:
    result = build_skill(load_skill(_skill(tmp_path, "alpha")), Target.PI)
    real = tmp_path / "real-out"
    real.mkdir()
    link = tmp_path / "out"
    link.symlink_to(real, target_is_directory=True)
    write_build(result, link / "dist")
    assert (real / "dist/pi/alpha/SKILL.md").is_file()

    (real / "dist/pi/alpha").rename(real / "dist/pi/moved")
    (real / "dist/pi/alpha").symlink_to(real / "dist/pi/moved", target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        write_build(result, link / "dist")


def test_symlinks_inside_a_skill_are_never_followed(tmp_path: Path) -> None:
    (tmp_path / "outside.txt").write_text("scripts/hidden.py\n")
    skill_dir = tmp_path / "symlink-skill"
    (skill_dir / "assets").mkdir(parents=True)
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: symlink-skill\ndescription: Checks that symlinks are not followed.\n"
        "---\n# Check\n\nSee assets/link.txt.\n"
    )
    (skill_dir / "scripts/hidden.py").write_text("print('hidden')\n")
    (skill_dir / "assets/link.txt").symlink_to(Path("../../outside.txt"))
    report = lint_skill(load_skill(skill_dir))
    assert [(d.severity.name, d.rule_id, d.path) for d in report.diagnostics] == [
        ("ERROR", "skill.unreachable", "scripts/hidden.py")
    ]


def test_symlinked_directory_inside_a_skill_is_not_traversed(tmp_path: Path) -> None:
    skill_dir = tmp_path / "symlink-dir"
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: symlink-dir\ndescription: Checks a symlinked directory.\n"
        "---\n# Check\n\nBody text.\n"
    )
    (skill_dir / "scripts/linked").symlink_to(Path(".."), target_is_directory=True)
    report = lint_skill(load_skill(skill_dir))
    assert [(d.severity.name, d.rule_id, d.path) for d in report.diagnostics] == [
        ("ERROR", "skill.unreachable", "scripts/linked")
    ]
