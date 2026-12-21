"""Rule suppression by rule id pattern."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from fnmatch import fnmatchcase

from skillint._model import Diagnostic, UsageError


@dataclass(frozen=True, slots=True)
class Ignores:
    """Rule id patterns to drop, for every skill and for skills by directory name."""

    patterns: tuple[str, ...] = ()
    per_skill: tuple[tuple[str, tuple[str, ...]], ...] = ()

    def hides(self, rule_id: str, skill_name: str | None = None) -> bool:
        if _matches(rule_id, self.patterns):
            return True
        return any(
            name == skill_name and _matches(rule_id, patterns) for name, patterns in self.per_skill
        )

    def filter(
        self, diagnostics: Iterable[Diagnostic], names: dict[str, str]
    ) -> tuple[Diagnostic, ...]:
        """Drop hidden diagnostics. `names` maps a diagnostic's skill root to its directory name."""
        if not self.patterns and not self.per_skill:
            return tuple(diagnostics)
        return tuple(
            item for item in diagnostics if not self.hides(item.rule_id, names.get(item.skill))
        )

    def with_patterns(self, extra: Iterable[str]) -> Ignores:
        return Ignores(tuple(dict.fromkeys((*self.patterns, *extra))), self.per_skill)

    def all_patterns(self) -> tuple[str, ...]:
        return (*self.patterns, *(item for _, patterns in self.per_skill for item in patterns))


def _matches(rule_id: str, patterns: Iterable[str]) -> bool:
    return any(fnmatchcase(rule_id, pattern) for pattern in patterns)


def check_patterns(patterns: Iterable[str], known: Collection[str], source: str) -> None:
    """Reject a pattern that matches no rule, so a typo cannot hide nothing in silence."""
    for pattern in patterns:
        if not any(fnmatchcase(rule_id, pattern) for rule_id in known):
            raise UsageError(f"{source}: no rule matches {pattern!r}")
