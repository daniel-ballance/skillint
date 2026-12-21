"""Check the effects of a target selection without writing artifacts."""

from collections.abc import Iterable
from dataclasses import dataclass

from skillint._links import CrossSkillLink
from skillint._model import (
    SKILL_MD,
    Diagnostic,
    MappingValue,
    Scalar,
    Severity,
    Skill,
    is_legal_root,
)
from skillint._reach import SkillAnalysis
from skillint._targets import BOOLEAN_KEYS, HOST_KEYS, Target, host_value, ships, uses_sibling

# Claude Code shows description and when_to_use together and cuts them at this length.
LISTING_MAX = 1536
_CHOICES = {
    "effort": ("low", "medium", "high", "xhigh", "max"),
    "shell": ("bash", "powershell"),
}


@dataclass(frozen=True, slots=True)
class _Setting:
    value: object
    line: int
    column: int


def _settings(skill: Skill) -> dict[str, _Setting]:
    settings: dict[str, _Setting] = {}
    metadata = skill.frontmatter_field("metadata")
    if isinstance(metadata, MappingValue):
        for entry in metadata.entries:
            key, value = entry.key, entry.value
            if isinstance(key, str) and key in HOST_KEYS and isinstance(value, str):
                settings[key] = _Setting(
                    host_value(key, value), entry.value_line, entry.value_column
                )
    flag = skill.frontmatter_field("disable-model-invocation")
    if isinstance(flag, Scalar):
        # Invalid top-level flags already have a portable lint diagnostic.
        if isinstance(flag.value, bool):
            settings[flag.key] = _Setting(flag.value, flag.line, flag.column)
        else:
            settings.pop(flag.key, None)
    return settings


def _names(targets: Iterable[Target]) -> str:
    return ", ".join(target.value for target in targets)


def check_settings(skill: Skill, targets: tuple[Target, ...]) -> Iterable[Diagnostic]:
    tools = skill.frontmatter_text("allowed-tools")
    if Target.PI in targets and tools is not None and tools.value.strip():
        yield Diagnostic(
            Severity.WARN,
            "pi.allowed-tools",
            skill.display_root,
            str(SKILL_MD),
            tools.line,
            tools.column,
            "Pi ignores allowed-tools. Configure tool access in the harness",
        )
    settings = _settings(skill)
    disabled = settings.get("disable-model-invocation")
    context = settings.get("context")
    for key, setting in settings.items():

        def finding(rule: str, severity: Severity, message: str) -> Diagnostic:
            return Diagnostic(
                severity,
                rule,
                skill.display_root,
                str(SKILL_MD),
                setting.line,
                setting.column,
                message,
            )

        supported = [t for t in targets if t in HOST_KEYS[key]]
        omitted = [t for t in targets if t not in HOST_KEYS[key]]
        if omitted:
            restriction = (key == "disable-model-invocation" and setting.value is True) or (
                key == "user-invocable" and setting.value is False
            )
            yield finding(
                "target.omitted",
                Severity.WARN if restriction else Severity.INFO,
                f"{_names(omitted)}: build removes {key}",
            )
        if not supported:
            continue
        if key in BOOLEAN_KEYS:
            if isinstance(setting.value, str):
                yield finding(
                    "target.boolean",
                    Severity.ERROR,
                    f'{_names(supported)}: set metadata.{key} to "true" or "false"',
                )
            elif (
                key == "user-invocable"
                and setting.value is False
                and disabled
                and disabled.value is True
            ):
                yield finding(
                    "claude-code.invocation",
                    Severity.ERROR,
                    "user-invocable is false and disable-model-invocation is true. Enable at least one invocation method",
                )
            elif key == "background" and (not context or context.value != "fork"):
                yield finding(
                    "claude-code.background",
                    Severity.WARN,
                    'metadata.background needs metadata.context set to "fork"',
                )
        elif key == "context" and setting.value != "fork":
            yield finding(
                "claude-code.context",
                Severity.ERROR,
                'set metadata.context to "fork" or remove it for inline execution',
            )
        elif key == "agent" and (not context or context.value != "fork"):
            yield finding(
                "claude-code.agent",
                Severity.WARN,
                'metadata.agent needs metadata.context set to "fork"',
            )
        elif key in _CHOICES and setting.value not in _CHOICES[key]:
            yield finding(
                f"claude-code.{key}",
                Severity.WARN,
                f"metadata.{key} is {setting.value!r}. Claude Code documents "
                + ", ".join(_CHOICES[key]),
            )
        elif key == "when_to_use" and isinstance(setting.value, str):
            description = skill.frontmatter_text("description")
            length = len(setting.value) + (len(description.value) if description else 0)
            if length > LISTING_MAX:
                yield finding(
                    "claude-code.listing",
                    Severity.WARN,
                    f"description and when_to_use total {length} characters. "
                    f"Claude Code cuts the skill listing at {LISTING_MAX}",
                )
        elif key == "hooks" and not _hook_map(setting.value):
            yield finding(
                "claude-code.hooks",
                Severity.WARN,
                "metadata.hooks should encode a JSON object mapping event names to matcher arrays",
            )


def _hook_map(value: object) -> bool:
    return isinstance(value, dict) and all(
        isinstance(groups, list)
        and all(
            isinstance(group, dict) and isinstance(group.get("hooks"), list) for group in groups
        )
        for groups in value.values()
    )


def check_links(
    skill: Skill, analysis: SkillAnalysis, targets: tuple[Target, ...], available: frozenset[str]
) -> Iterable[Diagnostic]:
    for link in analysis.links:
        outcome, _ = link.classification
        if not isinstance(outcome, CrossSkillLink) or is_legal_root(link.source):
            continue
        if outcome.path in (SKILL_MD, SKILL_MD.parent) and not any(
            c in link.target.raw for c in "?#"
        ):
            continue
        lost = [
            target
            for target in targets
            if ships(link.source, analysis, target)
            and not uses_sibling(target, outcome.name, available)
        ]
        if lost:
            yield Diagnostic(
                Severity.WARN,
                "target.link-detail",
                skill.display_root,
                str(link.source),
                link.target.line,
                link.target.column,
                f"{_names(lost)}: build drops the file, query or section when linking to {outcome.name!r} by name",
            )
