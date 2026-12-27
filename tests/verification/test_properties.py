"""Property-based invariants for skillint models, suppression, sanitization, and boundaries."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from skillint import Diagnostic, Severity, Target, build_skill, lint_skill, load_skill
from skillint._ignore import Ignores
from skillint._model import DESCRIPTION_MAX, NAME_MAX, FrozenMap
from skillint._output import _UNSAFE, printable
from skillint.cli import _github_escape

_SLUG_CHAR = st.sampled_from("abcdefghijklmnopqrstuvwxyz0123456789")
_SLUG_SEGMENT = st.text(alphabet=_SLUG_CHAR, min_size=1, max_size=12)
_VALID_NAMES = (
    st.lists(_SLUG_SEGMENT, min_size=1, max_size=5)
    .map("-".join)
    .filter(lambda name: len(name) <= NAME_MAX and "anthropic" not in name and "claude" not in name)
)
_SAFE_DESC_CHAR = st.sampled_from(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .,"
)
_VALID_DESCRIPTIONS = st.text(
    alphabet=_SAFE_DESC_CHAR, min_size=1, max_size=DESCRIPTION_MAX
).filter(
    lambda text: text.strip() != "" and not text.startswith((" ", ".")) and not text.endswith(" ")
)


@given(items=st.dictionaries(st.text(min_size=1, max_size=12), st.integers(-100, 100), max_size=12))
def test_frozen_map_order_independent_equality_and_hash(items: dict[str, int]) -> None:
    forward = FrozenMap(items)
    reversed_map = FrozenMap(list(reversed(list(items.items()))))
    assert forward == reversed_map == items, "FrozenMap equality must be order-independent"
    assert hash(forward) == hash(reversed_map), "Equal FrozenMaps must share a hash"
    assert len(forward) == len(items)
    snapshot = dict(items)
    items["__mutated__"] = 999
    assert dict(forward) == snapshot, "Mutating source dict must not mutate FrozenMap"


@given(
    rules=st.lists(
        st.sampled_from(
            ["skill.name", "skill.description", "validate.file-name", "markdown.MD012"]
        ),
        max_size=12,
    ),
    base=st.lists(st.sampled_from(["skill.*", "markdown.*", "validate.file-name"]), max_size=3),
    extra=st.lists(st.sampled_from(["skill.name", "validate.*", "markdown.*"]), max_size=3),
)
def test_ignores_filtering_is_monotonic_and_order_preserving(
    rules: list[str], base: list[str], extra: list[str]
) -> None:
    diagnostics = tuple(
        Diagnostic(Severity.WARN, rule_id, "demo", "SKILL.md", index + 1, 1, f"msg-{index}")
        for index, rule_id in enumerate(rules)
    )
    names = {"demo": "demo"}
    narrow = Ignores(tuple(base))
    broad = narrow.with_patterns(extra)
    kept_narrow = narrow.filter(diagnostics, names)
    kept_broad = broad.filter(diagnostics, names)
    assert set(kept_broad) <= set(kept_narrow), "Adding ignore patterns must never restore findings"
    indices = [diagnostics.index(item) for item in kept_broad]
    assert indices == sorted(indices), "Filtering diagnostics must preserve original order"


@given(text=st.text(max_size=120))
@example("\x00\x1b[31m\x7f\u202e\u2028line1\nline2:prop,val%")
def test_printable_and_github_escape_strip_unsafe_characters(text: str) -> None:
    rendered = printable(text)
    assert _UNSAFE.search(rendered) is None, "printable output must never contain unsafe controls"
    escaped = _github_escape(text, property=True)
    assert _UNSAFE.search(escaped) is None
    assert "\n" not in escaped and "\r" not in escaped
    assert ":" not in escaped and "," not in escaped, (
        "GitHub property escaping must encode colons and commas"
    )


@settings(max_examples=25, deadline=None)
@given(name=_VALID_NAMES, description=_VALID_DESCRIPTIONS)
@example(name="a" * 64, description="x" * 1024)
def test_valid_generated_skills_lint_clean_and_build(name: str, description: str) -> None:
    with tempfile.TemporaryDirectory() as raw:
        skill_dir = Path(raw) / name
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: {json.dumps(name)}\ndescription: {json.dumps(description)}\n"
            "---\n# Title\n\nBody text.\n",
            encoding="utf-8",
        )
        skill = load_skill(skill_dir)
        report = lint_skill(skill)
        assert not report.diagnostics, (
            f"valid generated descriptions up to 1024 chars must pass lint: {report.diagnostics}"
        )
        built = build_skill(skill, Target.PI)
        assert built.ok and len(built.skills) == 1
        out_md = next(f for f in built.skills[0].files if f.path.as_posix() == "SKILL.md")
        lines = out_md.data.decode("utf-8").splitlines()
        assert lines[1].startswith("name:") and lines[2].startswith("description:")
