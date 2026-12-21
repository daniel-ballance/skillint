from __future__ import annotations

import json
import re
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING

from skillint._build import build_collection, write_build
from skillint._config import find_config, load_config
from skillint._explain import Explanation, explain
from skillint._ignore import Ignores, check_patterns
from skillint._markdown import markdown_workers
from skillint._model import Diagnostic, Report, Severity, Skill, UsageError
from skillint._targets import Target

if TYPE_CHECKING:
    from skillint._judge import Oracle
from skillint._parse import check_skill_path, load_skill, scan_error
from skillint._rules import check_skills, rule_ids, validate_collection

_OUTPUT = (
    "[--format text|json|github] [--summary] [--min-severity info|warn|error] "
    "[--ignore RULE] [--config FILE]"
)
_TARGET = "[--target " + "|".join((*Target, "all")) + "]"
_CHECK = f"{_OUTPUT} [--fail-on error|warn] {_TARGET} [--explain] PATH..."
_LINT_USAGE = f"usage: skillint lint {_CHECK}"
_VALIDATE_USAGE = f"usage: skillint validate [--judge jev] {_CHECK}"
_BUILD_USAGE = f"usage: skillint build --out DIR {_TARGET} {_OUTPUT} PATH..."
_COMMAND_USAGE = {"lint": _LINT_USAGE, "validate": _VALIDATE_USAGE, "build": _BUILD_USAGE}
_USAGE = "\n".join(_COMMAND_USAGE.values())
_HELP_FLAGS = {"-h", "--help"}


@dataclass(frozen=True, slots=True)
class _Arguments:
    command: str
    style: str
    paths: tuple[str, ...]
    judge: str | None
    out: Path | None
    targets: tuple[Target, ...]
    explain: bool
    summary: bool
    min_severity: Severity
    fail_on: Severity
    ignores: Ignores


def main(argv: Sequence[str] | None = None) -> None:
    raise SystemExit(run(argv))


def run(argv: Sequence[str] | None = None, *, oracle: Oracle | None = None) -> int:
    tokens = list(sys.argv[1:] if argv is None else argv)
    if len(tokens) == 1 and tokens[0] in _HELP_FLAGS:
        print(f"{_USAGE}\n       skillint [-h | --help | --version]")
        return 0
    if tokens == ["--version"]:
        print(f"skillint {version('skillint')}")
        return 0
    try:
        args = _arguments(tokens)
        if args is None:
            return 0
        skills = _load_skills(args.paths)
        # A command line run may use every core. A library caller keeps one child.
        markdown_workers()
        if args.command == "build":
            report = _build_report(skills, args)
            explanations = []
        else:
            report, explanations = _report(skills, args, oracle)
        names = {skill.display_root: skill.directory_name for skill in skills}
        report = Report(args.ignores.filter(report.diagnostics, names))
    except UsageError as error:
        print(error, file=sys.stderr)
        return 2
    sys.stdout.write(_render(report, args, skills, explanations))
    return int(any(item.severity.meets(args.fail_on) for item in report.diagnostics))


def _skill_roots(path: Path) -> tuple[Path, ...]:
    check_skill_path(path)
    found: list[Path] = []
    for directory, dirs, files in path.walk(on_error=scan_error, follow_symlinks=False):
        if any(name.casefold() == "skill.md" for name in files):
            found.append(directory)
            dirs.clear()
            continue
        dirs[:] = sorted(name for name in dirs if not name.startswith("."))
        # Without follow_symlinks, a link to a directory is listed with the files.
        for name in sorted(files):
            link = directory / name
            if name.startswith(".") or not (link.is_symlink() and link.is_dir()):
                continue
            if _holds_skill_md(link):
                found.append(link)
            else:
                # Scanning through a link could leave the tree the caller named.
                print(f"note: skipped symlinked directory {link}: not a skill", file=sys.stderr)
    if not found:
        raise UsageError(f"no skill directory under {path}")
    return tuple(found)


def _holds_skill_md(directory: Path) -> bool:
    try:
        return any(child.name.casefold() == "skill.md" for child in directory.iterdir())
    except OSError as error:
        scan_error(error)
        return False


def _help(command: str) -> str:
    detail = {
        "lint": "Check skill structure, frontmatter, links and bundled files.",
        "validate": "Run lint, authoring and collection checks. --judge jev sends skill content to Jev.",
        "build": "Write host variants under --out. Repeat --target to select hosts (default all).",
    }[command]
    lines = [
        _COMMAND_USAGE[command],
        detail,
        "  --format        Print text (default), JSON or GitHub Actions annotations",
        "  --summary       Include skill and diagnostic counts before filtering",
        "  --min-severity  Show findings at this level or higher (default info)",
        "  --ignore        Drop a rule id or pattern such as 'markdown.*'. Repeat or use commas",
        "  --config        Read settings from this file instead of the nearest skillint.toml",
    ]
    if command != "build":
        lines.append("  --target        Check a build target. Repeat or use all for multiple hosts")
        lines.append("  --explain       Trace file reachability and exclusions")
        lines.append("  --fail-on       Exit 1 at this level or higher (default error)")
    lines.extend(
        [
            "  -h, --help      Show this help",
            "Exit 0 on success, 1 on findings at the failure threshold, 2 on usage or scan errors.",
        ]
    )
    return "\n".join(lines)


def _arguments(argv: list[str]) -> _Arguments | None:
    if not argv or argv[0] not in _COMMAND_USAGE:
        raise UsageError(_USAGE)
    command = argv[0]
    usage = _COMMAND_USAGE[command]
    allowed = {
        "--format",
        "--min-severity",
        "--target",
        "--ignore",
        "--config",
        *{
            "lint": ("--fail-on",),
            "validate": ("--judge", "--fail-on"),
            "build": ("--out",),
        }[command],
    }
    options: dict[str, str] = {}
    targets: list[Target] = []
    ignored: list[str] = []
    paths: list[str] = []
    show_explanations = False
    summary = False
    tokens = iter(argv[1:])
    for token in tokens:
        if token == "--":
            paths.extend(tokens)
            break
        if token in _HELP_FLAGS:
            print(_help(command))
            return None
        if token == "--explain" and command != "build":
            show_explanations = True
            continue
        if token == "--summary":
            summary = True
            continue
        if not token.startswith("-"):
            paths.append(token)
            continue
        name, equals, value = token.partition("=")
        if name not in allowed:
            raise UsageError(usage)
        if not equals:
            following = next(tokens, None)
            if following is None or following.startswith("-"):
                raise UsageError(usage)
            value = following
        if name == "--judge" and value != "jev":
            raise UsageError(f"unknown judge: {value}")
        if name == "--target":
            targets.extend(_targets(value))
        if name == "--ignore":
            ignored.extend(item.strip() for item in value.split(",") if item.strip())
        options[name] = value
    style = options.get("--format", "text")
    if style not in {"text", "json", "github"}:
        raise UsageError(f"unknown format: {style}")
    levels: dict[str, Severity] = {level.name.lower(): level for level in Severity}
    minimum = options.get("--min-severity", "info")
    failure = options.get("--fail-on", "error")
    if minimum not in levels:
        raise UsageError(f"unknown minimum severity: {minimum}")
    if failure not in {"warn", "error"}:
        raise UsageError(f"expected error or warn for --fail-on, got {failure!r}")
    if not levels[failure].meets(levels[minimum]):
        raise UsageError("--min-severity cannot hide findings that trigger --fail-on")
    out = options.get("--out")
    if not paths or (command == "build" and not out):
        raise UsageError(usage)
    ignores = _ignores(options.get("--config"), ignored)
    return _Arguments(
        command,
        style,
        tuple(paths),
        options.get("--judge"),
        Path(out) if out else None,
        tuple(dict.fromkeys(targets)) or (tuple(Target) if command == "build" else ()),
        show_explanations,
        summary,
        levels[minimum],
        levels[failure],
        ignores,
    )


def _ignores(config: str | None, ignored: list[str]) -> Ignores:
    from skillint._judge import judge_rule_ids

    known = rule_ids() | frozenset(judge_rule_ids())
    if config is not None:
        path: Path | None = Path(config)
        if not path.is_file():
            raise UsageError(f"config file does not exist: {config}")
    else:
        path = find_config(Path.cwd())
    ignores = Ignores()
    if path is not None:
        ignores = load_config(path)
        check_patterns(ignores.all_patterns(), known, str(path))
    check_patterns(ignored, known, "--ignore")
    return ignores.with_patterns(ignored)


def _targets(value: str) -> tuple[Target, ...]:
    if value == "all":
        return tuple(Target)
    try:
        return (Target(value),)
    except ValueError:
        raise UsageError(f"unknown target: {value}") from None


def _load_skills(paths: tuple[str, ...]) -> list[Skill]:
    seen: set[Path] = set()
    skills: list[Skill] = []
    for raw in paths:
        for root in _skill_roots(Path(raw)):
            resolved = root.resolve()
            if resolved not in seen:
                seen.add(resolved)
                skills.append(load_skill(root))
    return skills


def _build_report(skills: list[Skill], args: _Arguments) -> Report:
    assert args.out is not None
    result = build_collection(skills, args.targets, ignore=args.ignores)
    if not result.ok:
        return result.report
    try:
        out = args.out.resolve()
        sources = tuple(Path(skill.display_root).resolve() for skill in skills)
        for variant in result.skills:
            root = out / variant.target.value / variant.name
            if any(
                root.is_relative_to(source) or source.is_relative_to(root) for source in sources
            ):
                raise ValueError(f"output overlaps a source skill: {root}")
        write_build(result, args.out)
    except (OSError, ValueError) as error:
        diagnostic = Diagnostic(Severity.ERROR, "build.output", "", "", None, None, str(error))
        return Report((*result.report.diagnostics, diagnostic))
    return result.report


def _report(
    skills: list[Skill], args: _Arguments, oracle: Oracle | None
) -> tuple[Report, list[Explanation]]:
    diagnostics: list[Diagnostic] = []
    explanations: list[Explanation] = []
    available = frozenset(skill.directory_name for skill in skills)
    checked = check_skills(
        skills, validate=args.command == "validate", targets=args.targets, available=available
    )
    for skill, (report, analysis) in zip(skills, checked, strict=True):
        diagnostics.extend(report.diagnostics)
        if args.explain:
            explanations.extend(explain(skill, analysis, args.targets))
    if args.command == "validate":
        diagnostics.extend(validate_collection(skills).diagnostics)
    report = Report(tuple(diagnostics))
    if args.judge is not None:
        from skillint._judge import judge

        report = judge(skills, into=report, oracle=oracle)
    return report, explanations


def _render(
    report: Report, args: _Arguments, skills: list[Skill], explanations: list[Explanation]
) -> str:
    visible = [item for item in report.diagnostics if item.severity.meets(args.min_severity)]
    counts = Counter(item.severity for item in report.diagnostics)
    if args.style == "json":
        payload: dict[str, object] = {"diagnostics": [_json_item(item) for item in visible]}
        if args.explain:
            payload["files"] = [asdict(item) for item in explanations]
        if args.summary:
            payload["summary"] = {
                "skills": sorted(skill.display_root for skill in skills),
                "counts": {level.name.lower(): counts[level] for level in Severity},
                "shown": len(visible),
                "fail_on": args.fail_on.name.lower(),
            }
        return json.dumps(payload, indent=2) + "\n"
    line = _github_item if args.style == "github" else _text_item
    output = "".join(f"{line(item)}\n" for item in visible)
    for item in explanations:
        route = " -> ".join(item.chain) if item.chain else item.path
        hosts = f" [{', '.join(item.targets) or 'excluded'}]" if args.targets else ""
        output += _printable(f"FILE {item.reason} {item.skill}/{route}{hosts}") + "\n"
    if args.summary:
        output += (
            f"Skills checked {len(skills)} | ERROR {counts[Severity.ERROR]} | "
            f"WARN {counts[Severity.WARN]} | INFO {counts[Severity.INFO]} | "
            f"Shown {len(visible)}\n"
        )
    return output


# Control characters, line separators and bidirectional overrides from a skill
# must not move the cursor, add lines or reorder text in a terminal or a CI log.
_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")


def _printable(text: str) -> str:
    return _UNSAFE.sub(lambda match: match[0].encode("unicode_escape").decode("ascii"), text)


_GITHUB_LEVELS = {Severity.ERROR: "error", Severity.WARN: "warning", Severity.INFO: "notice"}


def _github_item(item: Diagnostic) -> str:
    """One workflow command, which GitHub Actions shows on the changed line."""
    file = f"{item.skill}/{item.path}" if item.skill and item.path else item.skill or item.path
    fields = [("file", file), ("line", item.line), ("col", item.column), ("title", item.rule_id)]
    if item.line is None:
        fields = [field for field in fields if field[0] != "col"]
    properties = ",".join(
        f"{name}={_github_escape(str(value), property=True)}"
        for name, value in fields
        if value not in (None, "")
    )
    message = _github_escape(item.message, property=False)
    return f"::{_GITHUB_LEVELS[item.severity]} {properties}::{message}"


def _github_escape(text: str, *, property: bool) -> str:
    # The runner decodes these after it splits a command, so a skill cannot add one.
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    if property:
        text = text.replace(":", "%3A").replace(",", "%2C")
    return _printable(text)


def _text_item(item: Diagnostic) -> str:
    return _printable(_text_line(item))


def _text_line(item: Diagnostic) -> str:
    location = item.skill
    if item.path:
        location = f"{location}/{item.path}" if location else item.path
    if item.line is not None:
        location = f"{location}:{item.line}" if location else str(item.line)
        if item.column is not None:
            location = f"{location}:{item.column}"
    if not location:
        return f"{item.severity.name} {item.rule_id} {item.message}"
    return f"{item.severity.name} {item.rule_id} {location} {item.message}"


def _json_item(item: Diagnostic) -> dict[str, object]:
    return {
        "severity": item.severity.name.lower(),
        "rule_id": item.rule_id,
        "skill": item.skill,
        "path": item.path,
        "line": item.line,
        "column": item.column,
        "message": item.message,
    }
