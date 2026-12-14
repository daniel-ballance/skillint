import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent
SKILL = ROOT / "validate-fixtures" / "description-when" / "description-when"


def test_lint_and_validate_do_not_import_the_sdk(tmp_path: Path) -> None:
    script = """
import sys
from skillint.cli import run

skill, out_dir = sys.argv[1], sys.argv[2]
run(["lint", skill])
run(["validate", skill])
run(["build", "--out", out_dir, "--target", "pi", skill])
assert "typesafe_sdk" not in sys.modules
assert "skillint._jev" not in sys.modules
assert "pymarkdown" not in sys.modules
"""
    completed = subprocess.run(
        [sys.executable, "-c", script, str(SKILL), str(tmp_path / "dist")],
        cwd=ROOT.parent,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
