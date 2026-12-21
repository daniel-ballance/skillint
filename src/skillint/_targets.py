"""Shared projection rules for checking and building host variants."""

import json
from collections.abc import Set
from enum import StrEnum
from pathlib import PurePosixPath

from skillint._model import Frontmatter, MappingValue, Scalar, is_legal_root
from skillint._reach import SkillAnalysis


class Target(StrEnum):
    PI = "pi"
    CLAUDE_CODE = "claude-code"
    CLAUDE_DESKTOP = "claude-desktop"
    CHATGPT_DESKTOP = "chatgpt-desktop"
    CODEX = "codex"


SIBLING_HOSTS = frozenset({Target.PI, Target.CLAUDE_CODE, Target.CODEX})
_CLAUDE_CODE_KEYS = (
    "argument-hint",
    "arguments",
    "when_to_use",
    "user-invocable",
    "disallowed-tools",
    "model",
    "effort",
    "context",
    "agent",
    "background",
    "hooks",
    "paths",
    "shell",
)
# Keys a host reads as booleans. In metadata they are the strings "true" and "false".
BOOLEAN_KEYS = frozenset({"user-invocable", "disable-model-invocation", "background"})
HOST_KEYS = {
    "disable-model-invocation": frozenset({Target.PI, Target.CLAUDE_CODE}),
    **{key: frozenset({Target.CLAUDE_CODE}) for key in _CLAUDE_CODE_KEYS},
}


def project_frontmatter(front: Frontmatter, target: Target) -> dict[str, object]:
    fields: dict[str, object] = {}
    lifted: dict[str, object] = {}
    for field in front.fields:
        if isinstance(field, Scalar):
            if field.key not in HOST_KEYS or target in HOST_KEYS[field.key]:
                fields[field.key] = field.value
            continue
        assert field.key == "metadata" and isinstance(field, MappingValue)
        metadata: dict[str, str] = {}
        for entry in field.entries:
            key, value = entry.key, entry.value
            assert isinstance(key, str) and isinstance(value, str)
            if key not in HOST_KEYS:
                metadata[key] = value
            elif target in HOST_KEYS[key]:
                lifted[key] = host_value(key, value)
        if metadata:
            fields["metadata"] = metadata
    # Hosts and people read the name and description first.
    ordered = {key: fields[key] for key in ("name", "description") if key in fields} | fields
    # An explicit top-level flag takes precedence over its metadata spelling.
    return ordered | {key: value for key, value in lifted.items() if key not in ordered}


def _reject_json_constant(value: str) -> None:
    raise ValueError(value)


def host_value(key: str, value: str) -> object:
    if key in BOOLEAN_KEYS and value in {"true", "false"}:
        return value == "true"
    if key == "hooks":
        try:
            parsed = json.loads(value, parse_constant=_reject_json_constant)
        except (ValueError, RecursionError):
            return value
        if isinstance(parsed, dict | list):
            return parsed
    return value


def ships(path: PurePosixPath, analysis: SkillAnalysis, target: Target) -> bool:
    if is_legal_root(path):
        return True
    if path in analysis.graph.dev_only:
        return False
    return target is Target.CODEX or path not in analysis.codex.paths or path in analysis.graph.hops


def uses_sibling(target: Target, name: str, available: Set[str]) -> bool:
    return target in SIBLING_HOSTS and name in available
