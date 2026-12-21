"""Compare the rule tally on a pinned public corpus with a recorded baseline.

Run with `uv run python benchmarks/corpus.py` from the project root. A change to a
rule shows up here as a changed count on real skills. Review the difference, then
record it with `--update`.

The corpus is Anthropic's public skills repository at a fixed commit. It is fetched
into `.corpus/`, read and never executed, and not redistributed with this project.
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

from skillint.cli import run

REPOSITORY = "https://github.com/anthropics/skills.git"
COMMIT = "c82f95bc9d46711013adb11f692bcd915f559ce0"
ROOT = Path(__file__).resolve().parent.parent
CHECKOUT = ROOT / ".corpus" / "anthropics-skills"
BASELINE = Path(__file__).with_name("corpus-baseline.json")


def main() -> int:
    _fetch()
    found = _tally()
    if "--update" in sys.argv[1:]:
        BASELINE.write_text(json.dumps(found, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"recorded {BASELINE.relative_to(ROOT)}")
        return 0
    expected = json.loads(BASELINE.read_text(encoding="utf-8"))
    if found == expected:
        print(f"corpus tally matches the baseline: {found['skills']} skills, {found['counts']}")
        return 0
    print("corpus tally differs from the baseline (rule: baseline -> now)")
    for level in ("error", "warn"):
        before, now = expected[level], found[level]
        for rule in sorted(set(before) | set(now)):
            if before.get(rule, 0) != now.get(rule, 0):
                print(f"  {level:5} {rule}: {before.get(rule, 0)} -> {now.get(rule, 0)}")
    for key in ("skills", "counts"):
        if expected[key] != found[key]:
            print(f"  {key}: {expected[key]} -> {found[key]}")
    print("review the change, then run: uv run python benchmarks/corpus.py --update")
    return 1


def _fetch() -> None:
    if _git("rev-parse", "HEAD", check=False) == COMMIT:
        return
    CHECKOUT.mkdir(parents=True, exist_ok=True)
    _git("init", "--quiet")
    _git("fetch", "--quiet", "--depth", "1", REPOSITORY, COMMIT)
    _git("checkout", "--quiet", "--detach", "FETCH_HEAD")


def _git(*args: str, check: bool = True) -> str:
    if not CHECKOUT.is_dir():
        if not check:
            return ""
        CHECKOUT.mkdir(parents=True)
    done = subprocess.run(
        ["git", "-C", str(CHECKOUT), *args], capture_output=True, text=True, check=check
    )
    return done.stdout.strip()


def _tally() -> dict[str, object]:
    # An empty configuration keeps a skillint.toml above this checkout out of the tally.
    empty = CHECKOUT.parent / "empty.toml"
    empty.write_text("", encoding="utf-8")
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = run(
            [
                "validate",
                "--format=json",
                "--summary",
                "--config",
                str(empty),
                str(CHECKOUT / "skills"),
            ]
        )
    if code == 2:
        raise SystemExit("skillint could not scan the corpus")
    report = json.loads(output.getvalue())
    tally: dict[str, object] = {
        "skills": len(report["summary"]["skills"]),
        "counts": report["summary"]["counts"],
    }
    for level in ("error", "warn"):
        rules = Counter(
            item["rule_id"] for item in report["diagnostics"] if item["severity"] == level
        )
        tally[level] = dict(sorted(rules.items()))
    return tally


if __name__ == "__main__":
    raise SystemExit(main())
