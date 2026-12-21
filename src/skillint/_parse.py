from __future__ import annotations

import os
import stat
from enum import Enum, auto
from io import StringIO
from pathlib import Path, PurePosixPath
from typing import TypeGuard

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.constructor import DuplicateKeyError, RoundTripConstructor
from ruamel.yaml.error import MarkedYAMLError, YAMLError
from ruamel.yaml.mergevalue import MergeValue
from ruamel.yaml.nodes import MappingNode, ScalarNode
from ruamel.yaml.representer import SafeRepresenter
from ruamel.yaml.resolver import VersionedResolver

from skillint._lines import split_lines
from skillint._model import (
    IGNORED_DIR_NAMES,
    SKILL_MD,
    Frontmatter,
    MappingEntry,
    MappingValue,
    Scalar,
    ScalarKind,
    SequenceValue,
    Skill,
    SkillFile,
    SkillMd,
    SkillMdFenced,
    SkillMdMissing,
    SkillMdOpenError,
    SkillMdUnreadable,
    UsageError,
    YamlError,
    _PresentField,
    is_ignored_file,
)

type _MergePositions = dict[tuple[int, int], tuple[int, int]]


class _Unsupported(Enum):
    YAML_VALUE = auto()


class _PositionedConstructor(RoundTripConstructor):
    def __init__(self, preserve_quotes: bool | None = None, loader: YAML | None = None) -> None:
        super().__init__(preserve_quotes=preserve_quotes, loader=loader)
        self.merge_positions: _MergePositions = {}

    def flatten_mapping(self, node: MappingNode) -> MergeValue:
        # ruamel removes the merge key before recording positions for mapping entries.
        for key, _ in node.value:
            if key.tag == "tag:yaml.org,2002:merge":
                start = node.start_mark
                mark = key.start_mark
                self.merge_positions[start.line, start.column] = mark.line, mark.column
                break
        return super().flatten_mapping(node)


def check_skill_path(path: Path) -> None:
    # A path the caller names may be a symlink or sit below one, as it does under
    # /tmp on macOS or in a dotfiles checkout. Links inside a skill are never followed.
    if not path.exists():
        raise UsageError(f"path does not exist: {path}")
    if not path.is_dir():
        raise UsageError(f"path is not a directory: {path}")


def load_skill(path: Path) -> Skill:
    check_skill_path(path)
    files = _files(path)
    return Skill(path.as_posix(), _directory_name(path), files, _document(files))


def _directory_name(path: Path) -> str:
    # A host sees the name a skill is installed under, so a link keeps its own name.
    if path.name in ("", ".", ".."):
        return path.resolve().name
    return path.name


def scan_error(error: OSError) -> None:
    raise UsageError(f"cannot scan directory: {error}") from error


def _files(root: Path) -> tuple[SkillFile, ...]:
    found: list[SkillFile] = []
    for dirpath, dirnames, filenames in os.walk(root, onerror=scan_error, followlinks=False):
        dirnames[:] = [name for name in dirnames if name not in IGNORED_DIR_NAMES]
        for name in dirnames:
            full = Path(dirpath) / name
            if not full.is_symlink():
                continue
            relative = PurePosixPath(full.relative_to(root).as_posix())
            found.append(SkillFile(relative, None))
        for name in filenames:
            if is_ignored_file(name):
                continue
            full = Path(dirpath) / name
            relative = PurePosixPath(full.relative_to(root).as_posix())
            found.append(_read_file(full, relative))
    found.sort(key=lambda item: item.path.as_posix())
    return tuple(found)


def _read_file(path: Path, relative: PurePosixPath) -> SkillFile:
    if not path.is_file(follow_symlinks=False):
        return SkillFile(relative, None)
    try:
        with open(path, "rb", opener=_open_regular) as stream:
            executable = bool(os.fstat(stream.fileno()).st_mode & 0o111)
            data = stream.read()
    except OSError:
        return SkillFile(relative, None)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = None
    return SkillFile(relative, text, data, executable)


def _open_regular(path: str, flags: int) -> int:
    # Refuse a leaf swapped to a symlink or a special file after the path check.
    fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("expected a regular skill file")
    except OSError:
        os.close(fd)
        raise
    return fd


_STRING_TAG = "tag:yaml.org,2002:str"
_YAML_1_1 = VersionedResolver(version=(1, 1))


class _PortableRepresenter(SafeRepresenter):
    """Quote strings that an older parser would read as another type."""


def _represent_text(representer: SafeRepresenter, data: str) -> ScalarNode:
    # Hosts read frontmatter with YAML 1.1 parsers too, where a plain `no` or `on` is a boolean.
    if _YAML_1_1.resolve(ScalarNode, data, (True, False)) != _STRING_TAG:
        return representer.represent_scalar(_STRING_TAG, data, style="'")
    return representer.represent_str(data)


_PortableRepresenter.add_representer(str, _represent_text)


def dump_frontmatter(fields: dict[str, object]) -> str:
    # ruamel defaults to YAML 1.2. Setting version explicitly emits a directive.
    yaml = YAML(typ="safe", pure=True)
    yaml.Representer = _PortableRepresenter
    yaml.default_flow_style = False
    yaml.sort_base_mapping_type_on_output = False
    # Keep each value on one line. Some hosts read frontmatter line by line.
    yaml.width = 1 << 20
    with StringIO() as output:
        yaml.dump(fields, output)
        return f"---\n{output.getvalue()}---\n"


def _document(files: tuple[SkillFile, ...]) -> SkillMd:
    roots = {file.path.as_posix(): file for file in files if len(file.path.parts) == 1}
    exact = roots.get(SKILL_MD.as_posix())
    if exact is not None:
        if exact.text is None:
            return SkillMdUnreadable("SKILL.md could not be read")
        return parse_skill_md(exact.text)
    folded = sorted(name for name in roots if name.casefold() == SKILL_MD.as_posix().casefold())
    return SkillMdMissing(folded[0] if folded else None)


def parse_skill_md(text: str) -> SkillMd:
    split = _split_fences(text)
    if isinstance(split, SkillMdOpenError):
        return split
    yaml_text, body, body_start_line = split
    return SkillMdFenced(
        parse_yaml_mapping(yaml_text, first_line=2, label="frontmatter"), body, body_start_line
    )


def _split_fences(
    text: str,
) -> tuple[str, str, int] | SkillMdOpenError:
    lines = split_lines(text, keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        return SkillMdOpenError(
            1,
            1,
            "SKILL.md must start with a YAML frontmatter fence",
        )
    for index in range(1, len(lines)):
        if lines[index].rstrip("\r\n") == "---":
            return (
                "".join(lines[1:index]),
                "".join(lines[index + 1 :]),
                index + 2,
            )
    return SkillMdOpenError(1, 1, "SKILL.md frontmatter fence is not closed")


def parse_yaml_mapping(text: str, *, first_line: int, label: str) -> Frontmatter | YamlError:
    parser = YAML(typ="rt")
    parser.version = (1, 2)
    parser.Constructor = _PositionedConstructor
    constructor: _PositionedConstructor = parser.constructor
    try:
        data = parser.load(text)
    except DuplicateKeyError as error:
        return _marked(error, f"duplicate {label} key", first_line)
    except MarkedYAMLError as error:
        return _marked(error, f"{label} YAML is invalid{_reason(error)}", first_line)
    except (
        YAMLError,
        AssertionError,
        AttributeError,
        LookupError,
        RecursionError,
        TypeError,
        ValueError,
    ):
        # ruamel can raise unmarked exceptions for malformed tags, merges and deep nesting.
        return YamlError(first_line, 1, f"{label} YAML is invalid")
    if not _is_yaml_mapping(data):
        return YamlError(first_line, 1, f"{label} must be a mapping")
    try:
        return Frontmatter(1, _fields(data, constructor.merge_positions, first_line))
    except RecursionError:
        return YamlError(first_line, 1, f"{label} YAML nesting is too deep")


def _reason(error: MarkedYAMLError) -> str:
    problem = error.problem
    if not isinstance(problem, str) or not problem.strip():
        return ""
    reason = f": {' '.join(problem.split())}"
    if "mapping values are not allowed" in problem:
        # By far the most common cause is a description that holds a colon.
        reason += '. Quote a value that contains ": "'
    return reason


def _marked(error: MarkedYAMLError, message: str, first_line: int) -> YamlError:
    mark = error.problem_mark
    if mark is None:
        return YamlError(first_line, 1, message)
    return YamlError(mark.line + first_line, _file_column(mark.column), message)


def _fields(
    data: CommentedMap, merges: _MergePositions, first_line: int
) -> tuple[_PresentField, ...]:
    found: list[_PresentField] = []
    plain: dict[int, object] = {}
    for key, value in data.items():
        key_line, key_column, value_line, value_column = _entry_position(
            data, key, merges, first_line
        )
        name = str(key)
        if _is_yaml_mapping(value):
            found.append(
                MappingValue(
                    name,
                    _entries(value, merges, plain, first_line),
                    key_line,
                    key_column,
                    key_line,
                    key_column,
                )
            )
        elif isinstance(value, CommentedSeq) and value.tag.value is None:
            found.append(SequenceValue(name, value_line, value_column, key_line, key_column))
        else:
            found.append(
                Scalar(
                    name,
                    _plain(value, plain),
                    value_line,
                    value_column,
                    _kind(value),
                    key_line,
                    key_column,
                )
            )
    return tuple(found)


def _entries(
    data: CommentedMap, merges: _MergePositions, plain: dict[int, object], first_line: int
) -> tuple[MappingEntry, ...]:
    return tuple(
        MappingEntry(
            _plain(key, plain),
            _plain(value, plain),
            *_entry_position(data, key, merges, first_line),
        )
        for key, value in data.items()
    )


def _entry_position(
    data: CommentedMap, key: object, merges: _MergePositions, first_line: int
) -> tuple[int, int, int, int]:
    positions = data.lc.data
    if positions is not None and key in positions:
        key_line, key_column, value_line, value_column = positions[key]
    else:
        start = (data.lc.line or 0, data.lc.col or 0)
        key_line, key_column = value_line, value_column = merges.get(start, start)
    return (
        key_line + first_line,
        _file_column(key_column),
        value_line + first_line,
        _file_column(value_column),
    )


def _is_yaml_mapping(value: object) -> TypeGuard[CommentedMap]:
    return type(value) is CommentedMap and value.tag.value is None


def _plain(value: object, memo: dict[int, object]) -> object:
    identity = id(value)
    if identity in memo:
        return memo[identity]
    if _is_yaml_mapping(value):
        mapping: dict[str, object] = {}
        memo[identity] = mapping
        for key, item in value.items():
            mapping[str(key)] = _plain(item, memo)
        return mapping
    if isinstance(value, CommentedSeq) and value.tag.value is None:
        sequence: list[object] = []
        memo[identity] = sequence
        for item in value:
            sequence.append(_plain(item, memo))
        return sequence
    if isinstance(value, bool | bytes) or value is None:
        return value
    if isinstance(value, str):
        return str(value)
    if isinstance(value, float):
        return float(value)
    if isinstance(value, int):
        return int(value)
    return _Unsupported.YAML_VALUE


def _kind(value: object) -> ScalarKind:
    if isinstance(value, bool):
        return ScalarKind.BOOL
    if isinstance(value, str):
        return ScalarKind.STRING
    if isinstance(value, int | float):
        return ScalarKind.NUMBER
    if value is None:
        return ScalarKind.NULL
    return ScalarKind.OTHER


def _file_column(yaml_column: int) -> int:
    return yaml_column + 1
