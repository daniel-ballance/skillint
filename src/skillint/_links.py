from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Set
from dataclasses import dataclass
from itertools import accumulate
from pathlib import PurePosixPath
from urllib.parse import unquote

from markdown_it import MarkdownIt
from markdown_it.rules_inline import StateInline, image, link
from markdown_it.token import Token

from skillint._lines import line_column, split_lines
from skillint._model import is_skill_name

_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")
MARKDOWN_SUFFIXES = frozenset({".md", ".markdown"})


@dataclass(frozen=True, slots=True)
class Span:
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class LinkTarget:
    raw: str
    path: str
    line: int
    column: int | None
    span: Span | None
    destination: Span | None
    label: str
    title: str


@dataclass(frozen=True, slots=True)
class FileLink:
    target: PurePosixPath


@dataclass(frozen=True, slots=True)
class DirectoryLink:
    target: PurePosixPath


@dataclass(frozen=True, slots=True)
class CrossSkillLink:
    name: str
    path: PurePosixPath


@dataclass(frozen=True, slots=True)
class BrokenLink:
    pass


@dataclass(frozen=True, slots=True)
class OutsideLink:
    pass


type LinkClassification = (
    tuple[FileLink | DirectoryLink | BrokenLink, str | None]
    | tuple[CrossSkillLink | OutsideLink, None]
)


@dataclass(frozen=True, slots=True)
class _InlineLink:
    span: Span
    destination: Span | None
    label: str


def markdown_parser() -> MarkdownIt:
    parser = MarkdownIt(options_update={"store_labels": True})
    parser.inline.ruler.at("link", _link_with_span)
    parser.inline.ruler.at("image", _image_with_span)
    return parser


def _link_with_span(state: StateInline, silent: bool) -> bool:
    return _with_span(state, silent, is_image=False)


def _image_with_span(state: StateInline, silent: bool) -> bool:
    return _with_span(state, silent, is_image=True)


def _with_span(state: StateInline, silent: bool, *, is_image: bool) -> bool:
    rule = image if is_image else link
    start, first_token = state.pos, len(state.tokens)
    matched = rule(state, silent)
    if not matched or silent:
        return matched
    end = state.pos
    kind = "image" if is_image else "link_open"
    token = next(token for token in state.tokens[first_token:] if token.type == kind)
    label_end = state.md.helpers.parseLinkLabel(state, start + int(is_image), not is_image)
    destination = None
    if "label" not in token.meta:
        path_start = label_end + 2
        while path_start < end and state.src[path_start] in " \t\n":
            path_start += 1
        parsed = state.md.helpers.parseLinkDestination(state.src, path_start, end)
        if parsed.ok:
            angle = int(state.src[path_start] == "<")
            destination = Span(path_start + angle, parsed.pos - angle)
    token.meta["source_span"] = _InlineLink(
        Span(start, end), destination, state.src[start : label_end + 1]
    )
    return matched


class _InlineSource:
    """Translate inline offsets through CommonMark's stripped block prefixes."""

    def __init__(self, token: Token, lines: list[str], starts: list[int], first: int) -> None:
        assert token.map is not None
        self._starts = [0]
        self._origins: list[int | None] = []
        for index, inline in enumerate(token.content.split("\n"), start=first + token.map[0]):
            self._starts.append(self._starts[-1] + len(inline) + 1)
            # A partially consumed indentation tab can leave synthetic spaces.
            content = inline.lstrip(" \t")
            at = lines[index].rfind(content) if index < first + token.map[1] else -1
            self._origins.append(
                starts[index] + at - len(inline) + len(content) if at >= 0 else None
            )

    def _offset(self, index: int) -> int | None:
        line = bisect_right(self._starts, index) - 1
        origin = self._origins[line]
        return None if origin is None else origin + index - self._starts[line]

    def span(self, span: Span | None) -> Span | None:
        if span is None or span.start == span.end:
            return None
        start, last = self._offset(span.start), self._offset(span.end - 1)
        if start is None or last is None:
            return None
        return Span(start, last + 1)


def link_targets(parser: MarkdownIt, text: str, *, skip_lines: int = 0) -> tuple[LinkTarget, ...]:
    found: list[LinkTarget] = []
    lines = split_lines(text.replace("\0", "\ufffd"), keepends=True)
    starts = list(accumulate(map(len, lines), initial=0))
    for token in parser.parse(text[starts[skip_lines] :]):
        if token.type != "inline" or not token.children or not token.map:
            continue
        source = _InlineSource(token, lines, starts, skip_lines)
        for child in token.children:
            if child.type == "link_open":
                raw = child.attrGet("href")
            elif child.type == "image":
                raw = child.attrGet("src")
            else:
                continue
            if not isinstance(raw, str):
                continue
            local = _local_path(raw)
            if local is None:
                continue
            inline = child.meta.get("source_span")
            span = destination = None
            label = ""
            if isinstance(inline, _InlineLink):
                span = source.span(inline.span)
                destination = source.span(inline.destination)
                label = inline.label
            location = destination or span
            line, column = (
                line_column(text, location.start)
                if location is not None
                else (skip_lines + token.map[0] + 1, None)
            )
            title = child.attrGet("title")
            found.append(
                LinkTarget(
                    raw,
                    local,
                    line,
                    column,
                    span,
                    destination,
                    label,
                    title if isinstance(title, str) else "",
                )
            )
    return tuple(found)


def classify_link(
    source: PurePosixPath,
    target: str,
    directory_name: str,
    files: Set[PurePosixPath],
) -> LinkClassification:
    parent = source.parent
    source_position = _walk_relative_path(parent, target)
    positions: tuple[_Position | None, ...] = (source_position,)
    if parent.parts:
        positions += (_walk_relative_path(PurePosixPath(), target),)
    local_paths = tuple(
        PurePosixPath(*position.parts)
        for position in positions
        if position is not None and position.levels == 0
    )
    escaped_paths = tuple(
        position.parts
        for position in positions
        if position is not None and position.levels == 1 and position.parts
    )
    self_path = next(
        (PurePosixPath(*rest) for name, *rest in escaped_paths if name == directory_name),
        None,
    )
    replacement = None
    if self_path is not None:
        replacement = self_path.as_posix()
        if self_path.parts and target.endswith("/"):
            replacement += "/"

    # These readings can resolve to different targets. Preserve the graph's precedence.
    for path in local_paths:
        if path in files:
            return FileLink(path), replacement
    if self_path is not None and self_path.parts and self_path in files:
        return FileLink(self_path), replacement
    for directory in (*local_paths, self_path):
        if directory is None or not directory.parts:
            continue
        prefix = directory.parts
        if any(file.parts[: len(prefix)] == prefix for file in files):
            return DirectoryLink(directory), replacement
    for name, *rest in escaped_paths:
        if name != directory_name and is_skill_name(name):
            return CrossSkillLink(name, PurePosixPath(*rest)), None
    if replacement is not None or source_position is None or source_position.levels == 0:
        return BrokenLink(), replacement
    return OutsideLink(), None


def _local_path(raw: str | None) -> str | None:
    if not raw or raw.startswith("#"):
        return None
    if _SCHEME.match(raw):
        return None
    path = raw.split("#", 1)[0].split("?", 1)[0]
    if path == "":
        return None
    return unquote(path)


@dataclass(frozen=True, slots=True)
class _Position:
    levels: int
    parts: tuple[str, ...]


def _walk_relative_path(base: PurePosixPath, target: str) -> _Position | None:
    if target.startswith(("/", "\\")):
        return None
    inside = list(base.parts)
    levels = 0
    outside: list[str] = []
    for part in PurePosixPath(target).parts:
        if part in ("", "."):
            continue
        if part == "..":
            if levels == 0 and inside:
                inside.pop()
            elif levels == 0:
                levels = 1
            elif outside:
                outside.pop()
            else:
                levels += 1
            continue
        if levels == 0:
            inside.append(part)
        else:
            outside.append(part)
    if levels == 0:
        return _Position(0, tuple(inside))
    return _Position(levels, tuple(outside))
