"""Exercise command entry points in subprocesses measured by pytest-cov."""

import subprocess
import sys

import pytest


@pytest.mark.parametrize("command", ["skillint"])
def test_guard_cli_help(command: str) -> None:
    script = (
        "from importlib.metadata import entry_points; import sys; "
        "entry = next(iter(entry_points(group='console_scripts', name=sys.argv.pop(1)))); "
        "sys.exit(entry.load()())"
    )
    result = subprocess.run(
        [sys.executable, "-c", script, command, "--help"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() or result.stderr.strip()
