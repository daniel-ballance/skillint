from __future__ import annotations

import posixpath
import re
import string
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import PurePosixPath
from textwrap import dedent

import mdurl

from skillint._codex import MANIFEST, CodexFiles, codex_files
from skillint._lines import line_column
from skillint._links import (
    MARKDOWN_SUFFIXES,
    DirectoryLink,
    FileLink,
    LinkClassification,
    LinkTarget,
    Span,
    classify_link,
    link_targets,
    markdown_parser,
)
from skillint._model import (
    SKILL_MD,
    Edge,
    FileMention,
    FrozenMap,
    ReferenceGraph,
    Skill,
    SkillFile,
    SkillMdFenced,
)
from skillint._python import PythonImport, python_imports

# mdurl 0.1.2 publishes its caches before filling them. Warm the ones markdown-it uses, once.
mdurl.encode("")
mdurl.decode("", mdurl.DECODE_DEFAULT_CHARS + "%")

_PATH_CHARS = frozenset(string.ascii_letters + string.digits + "._+-~")
_PUNCT = frozenset(".,;:!")
_PLACEHOLDER_CLOSERS = ">}"
_CLOSERS = frozenset(" \t\n\r)]>'\"`")
_MULTI_LETTER_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]+:")
_PYTHON_FENCE = re.compile(
    r"^[ \t]*```[ \t]*(?:python3?|py)\b[^\n]*\n(.*?)^[ \t]*```", re.DOTALL | re.MULTILINE
)
_DEV_DIRECTORIES = frozenset({"test", "tests", "__tests__", "evals"})
_DEV_MARKERS = frozenset({"test", "spec"})
# Written for people browsing the repository. The agent starts at SKILL.md.
_DEV_ROOT_NAMES = frozenset({"README", "README.md", "README.txt", "README.rst", "CHANGELOG.md"})


@dataclass(frozen=True, slots=True)
class LocatedLink:
    source: PurePosixPath
    target: LinkTarget
    classification: LinkClassification


@dataclass(frozen=True, slots=True)
class SkillAnalysis:
    imports: Mapping[PurePosixPath, tuple[PythonImport, ...]]
    graph: ReferenceGraph
    self_mentions: tuple[SelfMention, ...]
    backslash_mentions: tuple[BackslashMention, ...]
    links: tuple[LocatedLink, ...]
    codex: CodexFiles


def reference_graph(skill: Skill) -> ReferenceGraph:
    return analyze(skill).graph


def analyze(skill: Skill, *, codex: bool = True) -> SkillAnalysis:
    # The Codex manifest is recognized for every check, with or without a target.
    host = codex_files(skill) if codex else CodexFiles()
    if host.paths:
        # Manifest prose and undeclared fields are not references. Preserve
        # the path so explicit references from the skill still count.
        skill = replace(
            skill,
            files=tuple(
                replace(file, text="") if file.path == MANIFEST else file for file in skill.files
            ),
        )
    files = {file.path: file for file in skill.files}
    links = _classified_links(skill, files)
    by_source = _links_by_source(links)
    slashes = backslash_mentions(skill)
    imports = FrozenMap(
        {
            path: found
            for path, file in files.items()
            if file.text is not None and (found := _imports(path, file.text)) is not None
        }
    )
    edges, mentions = _edges(skill, files, by_source, slashes, imports)
    edges += tuple(Edge(MANIFEST, icon) for icon in sorted(host.paths - {MANIFEST}))
    hops = _hops(files, edges)
    return SkillAnalysis(
        imports,
        ReferenceGraph(
            edges,
            hops,
            _dev_only_paths(files, edges, hops) - host.paths,
            mentions,
        ),
        self_mentions(skill, files, by_source),
        slashes,
        links,
        host,
    )


def _imports(path: PurePosixPath, text: str) -> tuple[PythonImport, ...] | None:
    if path.suffix == ".py":
        return python_imports(text)
    if path.suffix in MARKDOWN_SUFFIXES and "```" in text:
        # A Python example in a document shows which bundled modules to import.
        return tuple(
            item
            for block in _PYTHON_FENCE.finditer(text)
            for item in python_imports(dedent(block[1]))
        )
    return None


def _classified_links(
    skill: Skill,
    files: dict[PurePosixPath, SkillFile],
) -> tuple[LocatedLink, ...]:
    parser = markdown_parser()
    paths = files.keys()
    found: list[LocatedLink] = []
    for file in skill.files:
        if file.text is None or file.path.suffix not in MARKDOWN_SUFFIXES:
            continue
        document = skill.skill_md
        skip_lines = (
            document.body_start_line - 1
            if (file.path == SKILL_MD and isinstance(document, SkillMdFenced))
            else 0
        )
        for link in link_targets(parser, file.text, skip_lines=skip_lines):
            classification = classify_link(file.path, link.path, skill.directory_name, paths)
            found.append(LocatedLink(file.path, link, classification))
    return tuple(found)


def _links_by_source(
    links: tuple[LocatedLink, ...],
) -> dict[PurePosixPath, tuple[LocatedLink, ...]]:
    found: dict[PurePosixPath, list[LocatedLink]] = {}
    for link in links:
        found.setdefault(link.source, []).append(link)
    return {source: tuple(items) for source, items in found.items()}


def _hops(
    files: dict[PurePosixPath, SkillFile],
    edges: tuple[Edge, ...],
) -> dict[PurePosixPath, int]:
    hops: dict[PurePosixPath, int] = {}
    skill_text = files.get(SKILL_MD)
    if skill_text is None or skill_text.text is None:
        return hops
    hops[SKILL_MD] = 0
    by_source = _by_source(edges)
    queue = [SKILL_MD]
    while queue:
        source = queue.pop(0)
        for edge in by_source.get(source, ()):
            if edge.target in hops:
                continue
            hops[edge.target] = hops[source] + 1
            target = files.get(edge.target)
            if target is not None and target.text is not None:
                queue.append(edge.target)
    return hops


def _dev_only_paths(
    files: dict[PurePosixPath, SkillFile],
    edges: tuple[Edge, ...],
    hops: dict[PurePosixPath, int],
) -> frozenset[PurePosixPath]:
    by_source = _by_source(edges)
    dev: set[PurePosixPath] = set()
    queue = [path for path in files if path not in hops and _is_dev_candidate(path)]
    while queue:
        source = queue.pop()
        if source in dev or source in hops:
            continue
        dev.add(source)
        for edge in by_source.get(source, ()):
            queue.append(edge.target)
    return frozenset(dev)


def _by_source(edges: tuple[Edge, ...]) -> dict[PurePosixPath, list[Edge]]:
    found: dict[PurePosixPath, list[Edge]] = {}
    for edge in edges:
        found.setdefault(edge.source, []).append(edge)
    return found


def _is_dev_candidate(path: PurePosixPath) -> bool:
    parents = path.parent.parts
    if not parents and path.name in _DEV_ROOT_NAMES:
        return True
    if path.suffix in MARKDOWN_SUFFIXES and "evals" not in parents:
        return False
    if any(part in _DEV_DIRECTORIES for part in parents):
        return True
    return _dev_filename(path.name)


def _dev_filename(name: str) -> bool:
    if name == "conftest.py":
        return True
    stem, dot, ext = name.rpartition(".")
    if dot == "" or ext == "" or stem == "":
        return False
    if stem.startswith("test_") or stem.endswith("_test"):
        return True
    head, _mark, marker = stem.rpartition(".")
    return head != "" and marker in _DEV_MARKERS


def _edges(
    skill: Skill,
    files: dict[PurePosixPath, SkillFile],
    links: dict[PurePosixPath, tuple[LocatedLink, ...]],
    slashes: tuple[BackslashMention, ...],
    imports: Mapping[PurePosixPath, tuple[PythonImport, ...]],
) -> tuple[tuple[Edge, ...], tuple[FileMention, ...]]:
    found: dict[Edge, None] = {}
    mentions: list[FileMention] = []
    directories = _directories(files)

    def add(source: PurePosixPath, target: PurePosixPath) -> None:
        if source != target:
            found[Edge(source, target)] = None

    license_path = _license_path(skill, files)
    if license_path is not None:
        add(SKILL_MD, license_path)
    for mention in slashes:
        add(mention.source, mention.target)

    for source, file in files.items():
        if file.text is None:
            continue
        for item in imports.get(source, ()):
            for target in _import_targets(source, item, files, directories):
                add(source, target)
        if source.suffix == ".py":
            # A module needs the marker of each package it lives in.
            for parent in (source.parent, *source.parent.parents):
                marker = parent / "__init__.py"
                if marker in files:
                    add(source, marker)
        for target in files:
            # Every literal spelling contains the basename. Links and imports
            # are resolved separately and can use different spellings.
            if target == source or target.name not in file.text:
                continue
            named = False
            for spelling in _file_spellings(source, target, skill.directory_name):
                for line, column in spelling_hits(file.text, spelling):
                    mentions.append(FileMention(source, target, line, column, spelling))
                    named = True
            if named:
                add(source, target)
        for directory in directories:
            if _mentioned(file.text, _directory_spellings(source, directory, skill.directory_name)):
                for target in files:
                    if _under(directory, target):
                        add(source, target)
        for link in links.get(source, ()):
            outcome, _ = link.classification
            if isinstance(outcome, FileLink):
                add(source, outcome.target)
                continue
            if not isinstance(outcome, DirectoryLink):
                continue
            for target in files:
                if _under(outcome.target, target):
                    add(source, target)
    return tuple(found), tuple(mentions)


def _import_targets(
    source: PurePosixPath,
    item: PythonImport,
    files: dict[PurePosixPath, SkillFile],
    directories: tuple[PurePosixPath, ...],
) -> tuple[PurePosixPath, ...]:
    """Resolve an import to bundled modules, without running anything."""
    here = source.parent
    if item.level:
        climb = item.level - 1
        if climb > len(here.parts):
            return ()
        bases: tuple[PurePosixPath, ...] = (PurePosixPath(*here.parts[: len(here.parts) - climb]),)
    else:
        # A script sees its own directory first. A parent directory answers when the
        # skill runs modules from its root, as `python -m scripts.tool` does.
        bases = (here, *here.parents)
    parts = tuple(item.module.split("."))
    for base in bases:
        found = _module_files(base, parts, item.names, files, directories)
        if found:
            return found
    return ()


def _module_files(
    base: PurePosixPath,
    parts: tuple[str, ...],
    names: tuple[str, ...],
    files: dict[PurePosixPath, SkillFile],
    directories: tuple[PurePosixPath, ...],
) -> tuple[PurePosixPath, ...]:
    found: list[PurePosixPath] = []
    directory = base
    for index, part in enumerate(parts):
        module = directory / f"{part}.py"
        if index == len(parts) - 1 and module in files:
            return (*found, module)
        package = directory / part
        marker = package / "__init__.py"
        if marker in files:
            found.append(marker)
        elif package not in directories:
            return ()
        directory = package
    # The import stopped at a package, so each imported name may be a module in it.
    for name in names:
        for candidate in (directory / f"{name}.py", directory / name / "__init__.py"):
            if candidate in files:
                found.append(candidate)
    return tuple(found)


def _directories(files: dict[PurePosixPath, SkillFile]) -> tuple[PurePosixPath, ...]:
    found: set[PurePosixPath] = set()
    for path in files:
        parent = path.parent
        while parent.as_posix() not in ("", "."):
            found.add(parent)
            parent = parent.parent
    return tuple(sorted(found, key=lambda item: item.as_posix()))


def _under(directory: PurePosixPath, path: PurePosixPath) -> bool:
    return path.parts[: len(directory.parts)] == directory.parts


def _file_spellings(
    source: PurePosixPath,
    target: PurePosixPath,
    directory_name: str,
) -> tuple[str, ...]:
    root = target.as_posix()
    found = [root, f"./{root}"]
    relative = _source_relative(source, target)
    if relative is not None:
        found.append(relative)
        if not relative.startswith("./"):
            found.append(f"./{relative}")
    found.extend(_self_spellings(source, root, directory_name))
    return tuple(dict.fromkeys(found))


def _directory_spellings(
    source: PurePosixPath,
    directory: PurePosixPath,
    directory_name: str,
) -> tuple[str, ...]:
    root = f"{directory.as_posix()}/"
    # A leading `./` or `../` marks a path, so those spellings need no trailing slash.
    found = [root, f"./{root}", f"./{directory.as_posix()}"]
    relative = _source_relative(source, directory)
    if relative is not None:
        found.append(f"{relative}/")
        if relative.startswith("../"):
            found.append(relative)
    found.extend(_self_spellings(source, root, directory_name))
    return tuple(dict.fromkeys(found))


def _self_spellings(
    source: PurePosixPath,
    relative: str,
    directory_name: str,
) -> tuple[str, ...]:
    root = f"../{directory_name}/{relative}"
    climbed = f"{'../' * (len(source.parent.parts) + 1)}{directory_name}/{relative}"
    found = [root, f"./{root}"]
    if climbed != root:
        found.extend((climbed, f"./{climbed}"))
    return tuple(found)


@dataclass(frozen=True, slots=True)
class SelfMention:
    path: str
    line: int
    column: int | None
    replacement: str
    span: Span | None


def self_mentions(
    skill: Skill,
    files: dict[PurePosixPath, SkillFile],
    links: dict[PurePosixPath, tuple[LocatedLink, ...]],
) -> tuple[SelfMention, ...]:
    directories = _directories(files)
    replacements = [target.as_posix() for target in files]
    replacements.extend(f"{directory.as_posix()}/" for directory in directories)
    found: list[SelfMention] = []
    seen: set[tuple[str, int, int | None]] = set()

    def add(
        path: str, line: int, column: int | None, replacement: str, span: Span | None = None
    ) -> None:
        key = (path, line, column)
        if key in seen:
            return
        seen.add(key)
        found.append(SelfMention(path, line, column, replacement, span))

    for source, file in files.items():
        if file.text is None:
            continue
        source_name = source.as_posix()
        if f"../{skill.directory_name}/" in file.text:
            for replacement in replacements:
                for spelling in _self_spellings(source, replacement, skill.directory_name):
                    for index in _spelling_indexes(file.text, spelling):
                        line, column = line_column(file.text, index)
                        add(
                            source_name,
                            line,
                            column,
                            replacement,
                            Span(index, index + len(spelling)),
                        )
        for link in links.get(source, ()):
            _, linked = link.classification
            if linked is not None:
                add(source_name, link.target.line, link.target.column, linked)
    return tuple(found)


def _source_relative(source: PurePosixPath, target: PurePosixPath) -> str | None:
    relative = posixpath.relpath(f"/skill/{target}", f"/skill/{source.parent}")
    if relative in {".", ".."} or relative == target.as_posix():
        return None
    return relative


def _license_path(skill: Skill, files: dict[PurePosixPath, SkillFile]) -> PurePosixPath | None:
    field = skill.frontmatter_text("license")
    if field is None or not field.value:
        return None
    path = PurePosixPath(field.value)
    if path.is_absolute() or ".." in path.parts or path not in files:
        return None
    return path


def spelling_hits(text: str, spelling: str) -> tuple[tuple[int, int], ...]:
    return tuple(line_column(text, index) for index in _spelling_indexes(text, spelling))


@dataclass(frozen=True, slots=True)
class BackslashMention:
    source: PurePosixPath
    target: PurePosixPath
    line: int
    column: int


def backslash_mentions(skill: Skill) -> tuple[BackslashMention, ...]:
    found: list[BackslashMention] = []
    for source in skill.files:
        if source.text is None or "\\" not in source.text:
            continue
        for target in skill.files:
            if target.path == source.path or "/" not in target.path.as_posix():
                continue
            spelling = target.path.as_posix().replace("/", "\\")
            for line, column in spelling_hits(source.text, spelling):
                found.append(BackslashMention(source.path, target.path, line, column))
    return tuple(found)


def _mentioned(text: str, spellings: tuple[str, ...]) -> bool:
    return any(_has_spelling(text, spelling) for spelling in spellings)


def _has_spelling(text: str, spelling: str) -> bool:
    return bool(_spelling_indexes(text, spelling))


def _spelling_indexes(text: str, spelling: str) -> tuple[int, ...]:
    found: list[int] = []
    start = 0
    while True:
        index = text.find(spelling, start)
        if index < 0:
            break
        end = index + len(spelling)
        if _left_ok(text, index) and _right_ok(text, end) and not _in_scheme(text, index):
            found.append(index)
        start = index + 1
    return tuple(found)


def _left_ok(text: str, index: int) -> bool:
    if index == 0:
        return True
    previous = text[index - 1]
    if previous == "/":
        return _placeholder_prefix(text, index - 1)
    return previous not in _PATH_CHARS


def _placeholder_prefix(text: str, slash: int) -> bool:
    if slash > 0 and text[slash - 1] in _PLACEHOLDER_CLOSERS:
        return True
    return _shell_variable(text, slash)


def _shell_variable(text: str, slash: int) -> bool:
    match = re.search(r"\$[A-Za-z_][A-Za-z0-9_]*$", text[:slash])
    if match is None:
        return False
    start = match.start()
    return start == 0 or text[start - 1] not in _PATH_CHARS


def _right_ok(text: str, end: int) -> bool:
    if end >= len(text):
        return True
    nxt = text[end]
    if nxt in "#?":
        return True
    if nxt in _PUNCT:
        after = end + 1
        return after >= len(text) or text[after] in _CLOSERS or text[after].isspace()
    return nxt not in _PATH_CHARS and nxt != "/"


def _in_scheme(text: str, index: int) -> bool:
    begin = index
    while begin > 0 and not text[begin - 1].isspace():
        begin -= 1
    span = text[begin:index].lstrip("([<\"'")
    return _MULTI_LETTER_SCHEME.match(span) is not None
