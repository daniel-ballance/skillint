from __future__ import annotations

import posixpath
import re
from collections.abc import Collection, Iterable, Set
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.parse import quote

from skillint._ignore import Ignores
from skillint._links import CrossSkillLink, DirectoryLink, FileLink, LinkTarget, Span
from skillint._model import (
    SKILL_MD,
    Diagnostic,
    Frontmatter,
    Report,
    Severity,
    Skill,
    SkillFile,
    SkillMdFenced,
    is_legal_root,
    is_skill_name,
)
from skillint._parse import dump_frontmatter
from skillint._reach import LocatedLink, SkillAnalysis
from skillint._rules import STRUCTURAL_RULE_IDS, check_skills, duplicate_name
from skillint._targets import Target, project_frontmatter, ships, uses_sibling

_PRECEDING_THE = re.compile(r"\bthe[ \t]+\Z", re.IGNORECASE)
_FOLLOWING_SKILL = re.compile(r"[ \t]+skill\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class BuiltFile:
    path: PurePosixPath
    data: bytes
    executable: bool = False


@dataclass(frozen=True, slots=True)
class BuiltSkill:
    target: Target
    name: str
    files: tuple[BuiltFile, ...]


@dataclass(frozen=True, slots=True)
class BuildResult:
    skills: tuple[BuiltSkill, ...]
    report: Report

    @property
    def ok(self) -> bool:
        return not _has_errors(self.report.diagnostics)


def build_skill(
    skill: Skill,
    target: Target,
    *,
    available_skills: Iterable[str] = (),
    ignore: Ignores | Iterable[str] = (),
) -> BuildResult:
    return _build((skill,), (target,), frozenset(available_skills), _ignores(ignore))


def build_collection(
    skills: Iterable[Skill], targets: Iterable[Target], *, ignore: Ignores | Iterable[str] = ()
) -> BuildResult:
    return _build(tuple(skills), tuple(dict.fromkeys(targets)), frozenset(), _ignores(ignore))


def _ignores(ignore: Ignores | Iterable[str]) -> Ignores:
    return ignore if isinstance(ignore, Ignores) else Ignores(tuple(ignore))


def _has_errors(diagnostics: Iterable[Diagnostic]) -> bool:
    return any(item.severity is Severity.ERROR for item in diagnostics)


def _build(
    skills: tuple[Skill, ...],
    targets: tuple[Target, ...],
    other_names: frozenset[str],
    ignores: Ignores,
) -> BuildResult:
    names = other_names.union(skill.directory_name for skill in skills)
    analyzed: list[tuple[Skill, SkillAnalysis]] = []
    diagnostics: list[Diagnostic] = []
    # The same lint and target checks that `lint --target` runs gate the build.
    checked = check_skills(skills, validate=False, targets=targets, available=names)
    for skill, (report, analysis) in zip(skills, checked, strict=True):
        analyzed.append((skill, analysis))
        diagnostics.extend(
            item
            for item in report.diagnostics
            if item.rule_id in STRUCTURAL_RULE_IDS
            or not ignores.hides(item.rule_id, skill.directory_name)
        )
    for duplicate in duplicate_name(skills):
        finding = duplicate.finding
        diagnostics.append(
            Diagnostic(
                Severity.ERROR,
                "build.duplicate-name",
                duplicate.skill,
                finding.path,
                finding.line,
                finding.column,
                finding.message,
            )
        )
    if _has_errors(diagnostics):
        return BuildResult((), Report(tuple(diagnostics)))

    for skill, analysis in analyzed:
        diagnostics.extend(_check_sources(skill, analysis))
    if _has_errors(diagnostics):
        return BuildResult((), Report(tuple(diagnostics)))

    built = tuple(
        _project(skill, analysis, target, names)
        for target in targets
        for skill, analysis in analyzed
    )
    return BuildResult(built, Report(tuple(diagnostics)))


def _in_source(path: PurePosixPath, analysis: SkillAnalysis) -> bool:
    return is_legal_root(path) or path not in analysis.graph.dev_only


def _check_sources(skill: Skill, analysis: SkillAnalysis) -> Iterable[Diagnostic]:
    for file in skill.files:
        if _in_source(file.path, analysis) and file.raw is None and file.text is None:
            yield Diagnostic(
                Severity.ERROR,
                "build.unreadable-file",
                skill.display_root,
                file.path.as_posix(),
                None,
                None,
                "file could not be read as a regular file",
            )
    for located in analysis.links:
        outcome, self_path = located.classification
        if (
            (isinstance(outcome, CrossSkillLink) or self_path is not None)
            and located.target.span is None
            and _in_source(located.source, analysis)
            and not is_legal_root(located.source)
        ):
            yield Diagnostic(
                Severity.ERROR,
                "build.link-span",
                skill.display_root,
                located.source.as_posix(),
                located.target.line,
                located.target.column,
                "could not locate the link in source",
            )


def _project(
    skill: Skill, analysis: SkillAnalysis, target: Target, available: Set[str]
) -> BuiltSkill:
    document = skill.skill_md
    assert isinstance(document, SkillMdFenced)
    front = document.frontmatter
    assert isinstance(front, Frontmatter)
    sources = {file.path: file.text for file in skill.files}
    edits: dict[str, list[tuple[Span, str]]] = {}
    for link in analysis.links:
        if is_legal_root(link.source) or not ships(link.source, analysis, target):
            continue
        text = sources[link.source]
        assert text is not None
        edit = _link_edit(link, text, target, available)
        if edit is not None:
            edits.setdefault(link.source.as_posix(), []).append(edit)
    for mention in analysis.self_mentions:
        if mention.span is not None:
            edits.setdefault(mention.path, []).append((mention.span, mention.replacement))

    files = tuple(
        _build_file(file, edits.get(file.path.as_posix(), ()), document, front, target)
        for file in skill.files
        if ships(file.path, analysis, target)
    )
    return BuiltSkill(target, skill.directory_name, files)


def _build_file(
    file: SkillFile,
    edits: Collection[tuple[Span, str]],
    document: SkillMdFenced,
    front: Frontmatter,
    target: Target,
) -> BuiltFile:
    text = file.text
    if file.path == SKILL_MD:
        assert text is not None
        start = len(text) - len(document.body)
        body = _rewrite(text, edits, start=start)
        data = (dump_frontmatter(project_frontmatter(front, target)) + body).encode("utf-8")
    elif text is not None and edits and not is_legal_root(file.path):
        rewritten = _rewrite(text, edits)
        prefix = b"\xef\xbb\xbf" if file.raw and file.raw.startswith(b"\xef\xbb\xbf") else b""
        data = prefix + rewritten.encode("utf-8")
    elif file.raw is not None:
        data = file.raw
    else:
        assert text is not None
        data = text.encode("utf-8")
    return BuiltFile(file.path, data, file.executable)


def _link_edit(
    located: LocatedLink, text: str, target: Target, available: Set[str]
) -> tuple[Span, str] | None:
    link = located.target
    outcome, self_path = located.classification
    if isinstance(outcome, CrossSkillLink):
        if not uses_sibling(target, outcome.name, available):
            span = link.span
            assert span is not None
            article = "" if _PRECEDING_THE.search(text, 0, span.start) else "the "
            noun = "" if _FOLLOWING_SKILL.match(text, span.end) else " skill"
            return span, f"{article}`{outcome.name}`{noun}"
        sibling = PurePosixPath(outcome.name, outcome.path).as_posix()
        relative = "../" * (len(located.source.parts)) + sibling
    elif self_path is not None:
        path = (
            outcome.target
            if isinstance(outcome, FileLink | DirectoryLink)
            else PurePosixPath(self_path)
        )
        relative = posixpath.relpath(f"/skill/{path}", f"/skill/{located.source.parent}")
    else:
        return None

    if link.path.endswith("/"):
        relative += "/"
    suffix = link.raw[len(link.raw.split("#", 1)[0].split("?", 1)[0]) :]
    destination = quote(relative, safe="/") + suffix
    return _change_destination(link, destination)


def _change_destination(link: LinkTarget, destination: str) -> tuple[Span, str]:
    if link.destination is not None:
        return link.destination, destination
    # Convert a reference-style use to inline syntax, preserving its label and title.
    assert link.span is not None
    title = ""
    if link.title:
        escaped = link.title.replace("\\", "\\\\").replace('"', '\\"')
        title = f' "{escaped}"'
    return link.span, f"{link.label}({destination}{title})"


def _rewrite(text: str, edits: Iterable[tuple[Span, str]], *, start: int = 0) -> str:
    pieces: list[str] = []
    cursor = start
    # A whole-link edit takes precedence over any destination or text mention it contains.
    for span, replacement in sorted(edits, key=lambda edit: (edit[0].start, -edit[0].end)):
        if span.start < cursor:
            continue
        pieces.extend((text[cursor : span.start], replacement))
        cursor = span.end
    pieces.append(text[cursor:])
    return "".join(pieces)


def write_build(result: BuildResult, out_dir: Path) -> None:
    """Write a successful build, replacing each emitted skill tree."""
    if not result.ok or not result.skills:
        return
    roots: dict[Path, BuiltSkill] = {}
    for skill in result.skills:
        if not is_skill_name(skill.name):
            raise ValueError(f"invalid output skill name: {skill.name!r}")
        root = Path(skill.target.value, skill.name)
        if root in roots:
            raise ValueError(f"duplicate output skill: {root}")
        roots[root] = skill
        for file in skill.files:
            if not _safe_path(file.path):
                raise ValueError(f"unsafe output file path: {file.path}")

    # The caller chose the output directory, so it may be a symlink or sit below one.
    # Nothing inside it may redirect a write.
    out_dir = out_dir.resolve()
    if out_dir.exists() and not out_dir.is_dir():
        raise ValueError(f"output path is not a directory: {out_dir}")
    for root in roots:
        for directory in (out_dir / root.parent, out_dir / root):
            if directory.is_symlink():
                raise ValueError(f"output path is a symlink: {directory}")
            if directory.exists() and not directory.is_dir():
                raise ValueError(f"output path is not a directory: {directory}")

    out_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".skill-build-", dir=out_dir) as temporary:
        stage = Path(temporary)
        for root, skill in roots.items():
            (stage / "new" / root).mkdir(parents=True)
            for file in skill.files:
                path = stage / "new" / root / file.path
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as stream:
                    stream.write(file.data)
                if file.executable:
                    # Grant execute wherever the new file grants read, as chmod +x does.
                    mode = path.stat().st_mode
                    path.chmod(mode | ((mode & 0o444) >> 2))
        _publish(stage, out_dir, roots)


def _safe_path(path: PurePosixPath) -> bool:
    return (
        bool(path.parts)
        and not path.is_absolute()
        and all(part != ".." and not any(char in part for char in "\\:\0") for part in path.parts)
    )


def _publish(stage: Path, out: Path, roots: Iterable[Path]) -> None:
    published: list[Path] = []
    backups: list[Path] = []
    try:
        for root in roots:
            destination = out / root
            destination.parent.mkdir(exist_ok=True)
            if destination.exists():
                backup = stage / "old" / root
                backup.parent.mkdir(parents=True, exist_ok=True)
                destination.rename(backup)
                backups.append(root)
            (stage / "new" / root).rename(destination)
            published.append(root)
    except OSError:
        for root in reversed(published):
            (out / root).rename(stage / "new" / root)
        for root in reversed(backups):
            (stage / "old" / root).rename(out / root)
        raise
