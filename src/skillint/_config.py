"""Read suppression settings from skillint.toml or pyproject.toml."""

from __future__ import annotations

import tomllib
from pathlib import Path

from skillint._ignore import Ignores
from skillint._model import UsageError

CONFIG_NAME = "skillint.toml"
_PYPROJECT = "pyproject.toml"
_KEYS = frozenset({"ignore", "per-skill-ignores"})


def find_config(start: Path) -> Path | None:
    for directory in (start, *start.parents):
        candidate = directory / CONFIG_NAME
        if candidate.is_file():
            return candidate
        pyproject = directory / _PYPROJECT
        if pyproject.is_file() and _has_tool_table(pyproject):
            return pyproject
    return None


def _has_tool_table(pyproject: Path) -> bool:
    # A pyproject.toml that belongs to another tool is not this linter's to reject.
    try:
        return _tool_table(_read(pyproject)) is not None
    except UsageError:
        return False


def load_config(path: Path) -> Ignores:
    data = _read(path)
    if path.name == _PYPROJECT:
        data = _tool_table(data) or {}
    unknown = sorted(set(data) - _KEYS)
    if unknown:
        raise UsageError(f"{path}: unknown setting {unknown[0]!r}")
    patterns = _strings(data.get("ignore", []), f"{path}: ignore")
    table = data.get("per-skill-ignores", {})
    if not isinstance(table, dict):
        raise UsageError(f"{path}: per-skill-ignores must be a table")
    per_skill = tuple(
        (name, _strings(value, f"{path}: per-skill-ignores.{name}"))
        for name, value in table.items()
    )
    return Ignores(patterns, per_skill)


def _read(path: Path) -> dict[str, object]:
    try:
        with path.open("rb") as stream:
            return tomllib.load(stream)
    except OSError as error:
        raise UsageError(f"cannot read config: {error}") from error
    except tomllib.TOMLDecodeError as error:
        raise UsageError(f"{path}: invalid TOML: {error}") from error


def _tool_table(data: dict[str, object]) -> dict[str, object] | None:
    tool = data.get("tool")
    table = tool.get("skillint") if isinstance(tool, dict) else None
    return table if isinstance(table, dict) else None


def _strings(value: object, label: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise UsageError(f"{label} must be a list of rule ids")
    return tuple(value)
