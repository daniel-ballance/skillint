"""Verify the built skillint wheel outside the source tree for library and CLI contracts."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

_LIBRARY_SCRIPT = """
import sys
from pathlib import Path
from skillint import Target, build_skill, lint_skill, load_skill, validate_skill

root = Path(sys.argv[1])
valid = root / "release-notes"
valid.mkdir()
(valid / "SKILL.md").write_text(
    "---\\n"
    "name: release-notes\\n"
    "description: Draft release notes from merged changes. Use when preparing a release.\\n"
    "metadata:\\n"
    '  disable-model-invocation: "true"\\n'
    "---\\n"
    "# Release notes\\n\\n"
    "Group changes by user impact.\\n",
    encoding="utf-8",
)
skill = load_skill(valid)
lint_report = lint_skill(skill)
if lint_report.diagnostics:
    raise SystemExit(f"installed library lint_skill failed on valid skill: {lint_report}")
validate_report = validate_skill(skill)
if any(d.severity.name == "ERROR" for d in validate_report.diagnostics):
    raise SystemExit(f"installed library validate_skill failed on valid skill: {validate_report}")
built = build_skill(skill, Target.PI)
if not built.ok or len(built.skills) != 1:
    raise SystemExit(f"installed library build_skill failed for pi: {built}")
skill_md = next(f for f in built.skills[0].files if f.path.as_posix() == "SKILL.md")
text = skill_md.data.decode("utf-8")
if "disable-model-invocation: true" not in text:
    raise SystemExit(
        f"installed library build_skill must lift disable-model-invocation for pi; got:\\n{text}"
    )

broken = root / "mismatch"
broken.mkdir()
(broken / "SKILL.md").write_text(
    "---\\nname: other-name\\ndescription: Checks mismatch.\\n---\\n# Mismatch\\n",
    encoding="utf-8",
)
bad_report = lint_skill(load_skill(broken))
if not any(d.rule_id == "skill.name" for d in bad_report.diagnostics):
    raise SystemExit(f"installed library lint_skill must reject name mismatch: {bad_report}")
"""


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"):
        env.pop(key, None)
    return env


def _run(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(args),
        cwd=cwd,
        env=_clean_env(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _install_wheel(work: Path, project: Path) -> Path:
    build = _run(work, "uv", "build", "--wheel", "--no-sources", "--out-dir", "dist", str(project))
    if build.returncode != 0:
        raise SystemExit(f"wheel build failed:\n{build.stdout}{build.stderr}")
    (wheel,) = (work / "dist").glob("*.whl")
    venv = _run(work, "uv", "venv", "--python", sys.executable, "consumer")
    if venv.returncode != 0:
        raise SystemExit(f"consumer venv creation failed:\n{venv.stdout}{venv.stderr}")
    bin_dir = work / "consumer" / "bin"
    install = _run(work, "uv", "pip", "install", "--python", str(bin_dir / "python"), str(wheel))
    if install.returncode != 0:
        raise SystemExit(f"wheel install failed:\n{install.stdout}{install.stderr}")
    return bin_dir


def _verify_library(work: Path, bin_dir: Path) -> None:
    fixtures = work / "fixtures"
    fixtures.mkdir()
    result = _run(work, str(bin_dir / "python"), "-I", "-c", _LIBRARY_SCRIPT, str(fixtures))
    if result.returncode != 0:
        raise SystemExit(result.stderr or result.stdout)


def _write_cli_fixtures(fixtures: Path) -> tuple[Path, Path]:
    valid = fixtures / "release-notes"
    valid.mkdir()
    (valid / "SKILL.md").write_text(
        "---\n"
        "name: release-notes\n"
        "description: Draft release notes from merged changes. Use when preparing a release.\n"
        "---\n"
        "# Release notes\n\n"
        "Group changes by user impact.\n",
        encoding="utf-8",
    )
    broken = fixtures / "mismatch"
    broken.mkdir()
    (broken / "SKILL.md").write_text(
        "---\nname: wrong-name\ndescription: Mismatched skill name.\n---\n# Broken\n",
        encoding="utf-8",
    )
    return valid, broken


def _verify_cli(work: Path, bin_dir: Path) -> None:
    binary = str(bin_dir / "skillint")
    fixtures = work / "cli-fixtures"
    fixtures.mkdir()
    valid, broken = _write_cli_fixtures(fixtures)

    plain = _run(work, binary, "lint", str(valid))
    if plain.returncode != 0 or plain.stdout != "" or plain.stderr != "":
        raise SystemExit(f"installed skillint lint default run failed: {plain}")

    summary = _run(work, binary, "validate", "--format", "json", "--summary", str(valid))
    if summary.returncode != 0 or summary.stderr != "":
        raise SystemExit(f"installed skillint validate --format json failed: {summary}")
    payload = json.loads(summary.stdout)
    if payload["diagnostics"] != [] or payload["summary"]["fail_on"] != "error":
        raise SystemExit(f"installed skillint json summary mismatch: {payload}")

    github = _run(work, binary, "lint", "--format", "github", str(broken))
    if (
        github.returncode != 1
        or "::error " not in github.stdout
        or "skill.name" not in github.stdout
    ):
        raise SystemExit(
            f"installed skillint --format github must emit ::error annotations; got: {github.stdout!r}"
        )

    out_dir = work / "built"
    built = _run(work, binary, "build", "--out", str(out_dir), "--target", "pi", str(valid))
    if built.returncode != 0 or not (out_dir / "pi" / "release-notes" / "SKILL.md").is_file():
        raise SystemExit(f"installed skillint build failed: {built}")

    missing = _run(work, binary, "lint", str(fixtures / "does-not-exist"))
    if missing.returncode != 2 or "does not exist" not in missing.stderr:
        raise SystemExit(f"installed skillint missing path must exit 2: {missing}")


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in {"library", "cli"}:
        raise SystemExit("usage: check_wheel.py <library|cli>")
    project = Path.cwd().resolve()
    with tempfile.TemporaryDirectory() as raw:
        work = Path(raw)
        bin_dir = _install_wheel(work, project)
        if argv[1] == "library":
            _verify_library(work, bin_dir)
        else:
            _verify_cli(work, bin_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
