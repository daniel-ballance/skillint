from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import PurePosixPath
from typing import Final, TypeIs

NAME_MAX = 64
DESCRIPTION_MAX = 1024
COMPATIBILITY_MAX = 500
BODY_LINE_MAX = 500
TEXT_LINE_MAX = 500
HOP_MAX = 3
NAME_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
ALLOWED_DIR_NAMES = frozenset({"assets", "references", "scripts"})
LEGAL_ROOT_NAMES = frozenset(
    f"{stem}{suffix}"
    for stem in ("LICENSE", "COPYRIGHT", "NOTICE")
    for suffix in ("", ".md", ".txt")
)
# Version control, operating system and interpreter leftovers are never skill content.
IGNORED_DIR_NAMES = frozenset(
    {".git", ".hg", ".svn", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
)
IGNORED_FILE_NAMES = frozenset(
    {
        ".DS_Store",
        "Thumbs.db",
        "desktop.ini",
        ".git",
        ".gitignore",
        ".gitattributes",
        ".gitkeep",
        ".gitmodules",
    }
)
IGNORED_FILE_SUFFIXES = frozenset({".pyc", ".pyo"})
SKILL_MD = PurePosixPath("SKILL.md")


def is_legal_root(path: PurePosixPath) -> bool:
    return len(path.parts) == 1 and path.name in LEGAL_ROOT_NAMES


def is_ignored_file(name: str) -> bool:
    return name in IGNORED_FILE_NAMES or PurePosixPath(name).suffix in IGNORED_FILE_SUFFIXES


class UsageError(Exception):
    pass


def is_skill_name(value: str) -> bool:
    return len(value) <= NAME_MAX and NAME_PATTERN.fullmatch(value) is not None


class ScalarKind(Enum):
    STRING = auto()
    BOOL = auto()
    NUMBER = auto()
    NULL = auto()
    OTHER = auto()


@dataclass(frozen=True, slots=True)
class Scalar[T = object]:
    key: str
    value: Final[T]
    line: int
    column: int
    kind: ScalarKind
    key_line: int
    key_column: int


@dataclass(frozen=True, slots=True)
class MappingEntry:
    key: object
    value: object
    key_line: int
    key_column: int
    value_line: int
    value_column: int


@dataclass(frozen=True, slots=True)
class MappingValue:
    key: str
    entries: tuple[MappingEntry, ...]
    line: int
    column: int
    key_line: int
    key_column: int


@dataclass(frozen=True, slots=True)
class SequenceValue:
    key: str
    line: int
    column: int
    key_line: int
    key_column: int


@dataclass(frozen=True, slots=True)
class Missing:
    pass


type _PresentField = Scalar | MappingValue | SequenceValue
type Field = _PresentField | Missing


def _is_text_scalar(field: Field) -> TypeIs[Scalar[str]]:
    return isinstance(field, Scalar) and isinstance(field.value, str)


@dataclass(frozen=True, slots=True)
class Frontmatter:
    open_line: int
    fields: tuple[_PresentField, ...]

    def field(self, key: str) -> Field:
        for item in self.fields:
            if item.key == key:
                return item
        return Missing()


@dataclass(frozen=True, slots=True)
class YamlError:
    line: int
    column: int
    message: str


type FrontmatterResult = Frontmatter | YamlError


@dataclass(frozen=True, slots=True)
class SkillMdFenced:
    frontmatter: FrontmatterResult
    body: str
    body_start_line: int


@dataclass(frozen=True, slots=True)
class SkillMdOpenError:
    line: int
    column: int
    message: str


@dataclass(frozen=True, slots=True)
class SkillMdMissing:
    found_name: str | None


@dataclass(frozen=True, slots=True)
class SkillMdUnreadable:
    message: str


type SkillMd = SkillMdFenced | SkillMdOpenError | SkillMdMissing | SkillMdUnreadable


@dataclass(frozen=True, slots=True)
class SkillFile:
    path: PurePosixPath
    text: str | None
    raw: bytes | None = None
    executable: bool = False


@dataclass(frozen=True, slots=True)
class Skill:
    display_root: str
    directory_name: str
    files: tuple[SkillFile, ...]
    skill_md: SkillMd

    def frontmatter_field(self, key: str) -> Field:
        document = self.skill_md
        if not isinstance(document, SkillMdFenced):
            return Missing()
        front = document.frontmatter
        if not isinstance(front, Frontmatter):
            return Missing()
        return front.field(key)

    def frontmatter_text(self, key: str) -> Scalar[str] | None:
        field = self.frontmatter_field(key)
        return field if _is_text_scalar(field) else None


class Severity(Enum):
    # Lower values sort first and meet less severe reporting thresholds.
    ERROR = 1
    WARN = 2
    INFO = 3

    def meets(self, threshold: Severity) -> bool:
        return self.value <= threshold.value


@dataclass(frozen=True, slots=True)
class Finding:
    message: str
    path: str
    line: int | None = None
    column: int | None = None


def _at(
    field: Scalar | MappingValue | SequenceValue,
    message: str,
) -> Finding:
    return Finding(message, SKILL_MD.as_posix(), field.line, field.column)


@dataclass(frozen=True, slots=True)
class Diagnostic:
    severity: Severity
    rule_id: str
    skill: str
    path: str
    line: int | None
    column: int | None
    message: str

    def sort_key(self) -> tuple[object, ...]:
        return (
            self.skill,
            self.path,
            self.line if self.line is not None else 0,
            self.column if self.column is not None else 0,
            self.severity.value,
            self.rule_id,
            self.message,
        )


@dataclass(frozen=True, slots=True)
class Report:
    diagnostics: tuple[Diagnostic, ...]

    def __post_init__(self) -> None:
        ordered = tuple(sorted(self.diagnostics, key=Diagnostic.sort_key))
        object.__setattr__(self, "diagnostics", ordered)


@dataclass(frozen=True, slots=True)
class Edge:
    source: PurePosixPath
    target: PurePosixPath


@dataclass(frozen=True, slots=True)
class FileMention:
    source: PurePosixPath
    target: PurePosixPath
    line: int
    column: int
    spelling: str


class FrozenMap[K, V](Mapping[K, V]):
    """A read-only mapping with value semantics: equal, hashable and picklable."""

    __slots__ = ("_items",)
    _items: dict[K, V]

    def __init__(self, items: Mapping[K, V] | Iterable[tuple[K, V]] = ()) -> None:
        object.__setattr__(self, "_items", dict(items))

    def __getitem__(self, key: K) -> V:
        return self._items[key]

    def __iter__(self) -> Iterator[K]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def __hash__(self) -> int:
        return hash(frozenset(self._items.items()))

    def __repr__(self) -> str:
        return f"FrozenMap({self._items!r})"

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError(f"cannot assign to field {name!r}")

    def __delattr__(self, name: str) -> None:
        raise AttributeError(f"cannot delete field {name!r}")

    def __reduce__(self) -> tuple[type[FrozenMap[K, V]], tuple[dict[K, V]]]:
        return FrozenMap, (dict(self._items),)


@dataclass(frozen=True, slots=True)
class ReferenceGraph:
    edges: tuple[Edge, ...]
    hops: Mapping[PurePosixPath, int]
    dev_only: frozenset[PurePosixPath]
    mentions: tuple[FileMention, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "hops", FrozenMap(self.hops))
