from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from enum import Enum, auto

from skillint._lines import split_lines
from skillint._links import BrokenLink, CrossSkillLink, OutsideLink
from skillint._markdown import scan_markdown, worker_limit
from skillint._model import (
    ALLOWED_DIR_NAMES,
    BODY_LINE_MAX,
    COMPATIBILITY_MAX,
    DESCRIPTION_MAX,
    HOP_MAX,
    NAME_MAX,
    NAME_PATTERN,
    SKILL_MD,
    TEXT_LINE_MAX,
    Diagnostic,
    Finding,
    Frontmatter,
    MappingEntry,
    MappingValue,
    Missing,
    Report,
    Scalar,
    ScalarKind,
    SequenceValue,
    Severity,
    Skill,
    SkillMdFenced,
    SkillMdMissing,
    SkillMdOpenError,
    SkillMdUnreadable,
    YamlError,
    _at,
    _is_text_scalar,
    is_legal_root,
    is_skill_name,
)
from skillint._preflight import check_links, check_settings
from skillint._reach import SkillAnalysis, analyze
from skillint._targets import Target
from skillint._validate import (
    description_person,
    description_vague,
    description_when,
    evals,
    file_name,
    name_generic,
    reference_depth,
    reference_toc,
    script_dependencies,
    script_intent,
    skill_md_tokens,
    time_sensitive,
)


class Needs(Enum):
    ALWAYS = auto()
    TEXT = auto()
    FENCED = auto()
    MAPPING = auto()

    def met(self, skill: Skill) -> bool:
        document = skill.skill_md
        if self is Needs.ALWAYS:
            return True
        if self is Needs.TEXT:
            return not isinstance(document, SkillMdMissing)
        if not isinstance(document, SkillMdFenced):
            return False
        if self is Needs.FENCED:
            return True
        return isinstance(document.frontmatter, Frontmatter)


@dataclass(frozen=True, slots=True)
class FixedRule:
    id: str
    severity: Severity
    needs: Needs
    check: Callable[[Skill], tuple[Finding, ...]]


@dataclass(frozen=True, slots=True)
class AnalysisRule:
    id: str
    severity: Severity
    needs: Needs
    check: Callable[[Skill, SkillAnalysis], tuple[Finding, ...]]


def _skill_md_exists(skill: Skill) -> tuple[Finding, ...]:
    document = skill.skill_md
    if not isinstance(document, SkillMdMissing):
        return ()
    if document.found_name is None:
        message = "SKILL.md is missing"
    else:
        message = f"SKILL.md must use that exact case, found '{document.found_name}'"
    return (Finding(message, SKILL_MD.as_posix()),)


def _frontmatter(skill: Skill) -> tuple[Finding, ...]:
    document = skill.skill_md
    if isinstance(document, SkillMdUnreadable):
        return (Finding(document.message, SKILL_MD.as_posix(), 1, 1),)
    if isinstance(document, SkillMdOpenError):
        return (
            Finding(
                document.message,
                SKILL_MD.as_posix(),
                document.line,
                document.column,
            ),
        )
    if isinstance(document, SkillMdFenced) and isinstance(document.frontmatter, YamlError):
        error = document.frontmatter
        return (Finding(error.message, SKILL_MD.as_posix(), error.line, error.column),)
    return ()


_RESERVED_NAME_WORDS = ("anthropic", "claude")
_XML_TAG = re.compile(r"</?[A-Za-z][^<>]*>")


def _name_reserved(skill: Skill) -> tuple[Finding, ...]:
    field = skill.frontmatter_text("name")
    if field is None:
        return ()
    folded = field.value.casefold()
    if not any(word in folded for word in _RESERVED_NAME_WORDS):
        return ()
    return (_at(field, "name must not contain 'anthropic' or 'claude'"),)


def _description_xml(skill: Skill) -> tuple[Finding, ...]:
    field = skill.frontmatter_text("description")
    if field is None or _XML_TAG.search(field.value) is None:
        return ()
    return (_at(field, "description must not contain an XML tag"),)


_ASCII_TEXT_KEYS = ("description", "compatibility", "license", "allowed-tools")


def _ascii(skill: Skill) -> tuple[Finding, ...]:
    # A name outside ASCII already fails the name pattern.
    found: list[Finding] = []
    for key in _ASCII_TEXT_KEYS:
        field = skill.frontmatter_text(key)
        if field is not None and not field.value.isascii():
            found.append(_at(field, f"{key} must be ASCII; found {_first_non_ascii(field.value)}"))
    metadata = skill.frontmatter_field("metadata")
    if isinstance(metadata, MappingValue):
        for entry in metadata.entries:
            if not isinstance(entry.key, str) or not isinstance(entry.value, str):
                continue
            text = entry.key + entry.value
            if not text.isascii():
                found.append(
                    _entry(
                        entry,
                        f"metadata.{entry.key} must be ASCII; found {_first_non_ascii(text)}",
                    )
                )
    return tuple(found)


def _first_non_ascii(text: str) -> str:
    char = next(item for item in text if not item.isascii())
    shown = f"'{char}' " if char.isprintable() else ""
    return f"{shown}(U+{ord(char):04X})"


def _dir_name(skill: Skill) -> tuple[Finding, ...]:
    if is_skill_name(skill.directory_name):
        return ()
    return (
        Finding(
            f"directory name must match {NAME_PATTERN.pattern} and be at most {NAME_MAX} characters",
            "",
        ),
    )


def _unknown_key(skill: Skill) -> tuple[Finding, ...]:
    document = skill.skill_md
    assert isinstance(document, SkillMdFenced)
    front = document.frontmatter
    assert isinstance(front, Frontmatter)
    allowed = {rule.key for rule in RULES if isinstance(rule, FieldRule)}
    found: list[Finding] = []
    for field in front.fields:
        if isinstance(field, Missing) or field.key in allowed:
            continue
        found.append(
            Finding(
                f"unknown frontmatter key '{field.key}'",
                SKILL_MD.as_posix(),
                field.key_line,
                field.key_column,
            )
        )
    return tuple(found)


def _body_empty(skill: Skill) -> tuple[Finding, ...]:
    document = skill.skill_md
    assert isinstance(document, SkillMdFenced)
    if document.body.strip():
        return ()
    return (
        Finding(
            "SKILL.md must have a non-empty body",
            SKILL_MD.as_posix(),
            document.body_start_line,
            1,
        ),
    )


def _body_lines(skill: Skill) -> tuple[Finding, ...]:
    document = skill.skill_md
    assert isinstance(document, SkillMdFenced)
    if len(split_lines(document.body)) <= BODY_LINE_MAX:
        return ()
    return (
        Finding(
            f"SKILL.md body must be at most {BODY_LINE_MAX} lines",
            SKILL_MD.as_posix(),
            document.body_start_line + BODY_LINE_MAX,
            1,
        ),
    )


# Files an agent reads as instructions or code. Data, markup and schema files are exempt.
_READ_SUFFIXES = frozenset(
    """
    .md .markdown .txt .rst .py .sh .bash .zsh .ps1 .js .mjs .cjs .jsx .ts .mts .cts .tsx
    .rb .pl .php .lua .go .rs
    """.split()
) | {""}


def _text_lines(skill: Skill) -> tuple[Finding, ...]:
    found: list[Finding] = []
    for file in skill.files:
        if file.path == SKILL_MD or file.text is None or is_legal_root(file.path):
            continue
        if file.path.suffix.lower() not in _READ_SUFFIXES:
            continue
        if len(split_lines(file.text)) <= TEXT_LINE_MAX:
            continue
        found.append(
            Finding(
                f"file must be at most {TEXT_LINE_MAX} lines",
                file.path.as_posix(),
                TEXT_LINE_MAX + 1,
                1,
            )
        )
    return tuple(found)


def _hop_depth(skill: Skill, analysis: SkillAnalysis) -> tuple[Finding, ...]:
    graph = analysis.graph
    found: list[Finding] = []
    for path, hop in graph.hops.items():
        if hop <= HOP_MAX or path in graph.dev_only:
            continue
        if path.suffix == ".py":
            # An import chain is not reading depth. The interpreter follows it, not the agent.
            continue
        found.append(
            Finding(
                f"file is {hop} hops from SKILL.md, limit is {HOP_MAX}",
                path.as_posix(),
            )
        )
    return tuple(found)


def _unreachable(skill: Skill, analysis: SkillAnalysis) -> tuple[Finding, ...]:
    graph = analysis.graph
    found: list[Finding] = []
    for file in skill.files:
        if (
            file.path == SKILL_MD
            or file.path in graph.hops
            or file.path in analysis.codex.paths
            or file.path in graph.dev_only
            or is_legal_root(file.path)
        ):
            continue
        found.append(
            Finding(
                "nothing reachable from SKILL.md names this file",
                file.path.as_posix(),
            )
        )
    return tuple(found)


def _dev_only(skill: Skill, analysis: SkillAnalysis) -> tuple[Finding, ...]:
    return tuple(
        Finding("development-only file; the build strips it", path.as_posix())
        for path in sorted(analysis.graph.dev_only, key=lambda item: item.as_posix())
    )


def _link_target(skill: Skill, analysis: SkillAnalysis) -> tuple[Finding, ...]:
    found: list[Finding] = []
    for link in analysis.links:
        outcome, _ = link.classification
        target = link.target
        if isinstance(outcome, BrokenLink):
            message = f"link target '{target.raw}' does not resolve to a file in the skill"
        elif isinstance(outcome, OutsideLink):
            message = f"link target '{target.raw}' points outside the skill"
        else:
            continue
        found.append(Finding(message, link.source.as_posix(), target.line, target.column))
    return tuple(found)


@dataclass(frozen=True, slots=True)
class MarkdownRule:
    id: str
    severity: Severity

    @property
    def markdown_id(self) -> str:
        prefix = "markdown."
        if not self.id.startswith(prefix):
            raise KeyError(self.id)
        return self.id.removeprefix(prefix)


@dataclass(frozen=True, slots=True)
class ScanFailureRule:
    id: str
    severity: Severity


_WARN_MARKDOWN = (
    "MD011",
    "MD018",
    "MD020",
    "MD037",
    "MD042",
    "MD051",
    "MD056",
)
_INFO_MARKDOWN = (
    "MD001",
    "MD003",
    "MD004",
    "MD005",
    "MD007",
    "MD009",
    "MD010",
    "MD012",
    "MD014",
    "MD019",
    "MD021",
    "MD022",
    "MD023",
    "MD024",
    "MD025",
    "MD026",
    "MD027",
    "MD028",
    "MD029",
    "MD030",
    "MD031",
    "MD032",
    "MD035",
    "MD036",
    "MD038",
    "MD039",
    "MD040",
    "MD041",
    "MD043",
    "MD044",
    "MD045",
    "MD046",
    "MD047",
    "MD048",
    "MD049",
    "MD050",
    "MD053",
    "MD054",
    "MD055",
    "MD058",
    "MD059",
    "MD060",
)
_MARKDOWN_RULES = tuple(
    MarkdownRule(f"markdown.{rule_id}", Severity.WARN) for rule_id in _WARN_MARKDOWN
) + tuple(MarkdownRule(f"markdown.{rule_id}", Severity.INFO) for rule_id in _INFO_MARKDOWN)


def _self_reference(skill: Skill, analysis: SkillAnalysis) -> tuple[Finding, ...]:
    return tuple(
        Finding(
            f"refers to its own directory by name; write '{mention.replacement}'",
            mention.path,
            mention.line,
            mention.column,
        )
        for mention in analysis.self_mentions
    )


def _cross_skill_link(skill: Skill, analysis: SkillAnalysis) -> tuple[Finding, ...]:
    found: list[Finding] = []
    for link in analysis.links:
        outcome, _ = link.classification
        if not isinstance(outcome, CrossSkillLink):
            continue
        found.append(
            Finding(
                f"link to skill '{outcome.name}'; the build rewrites it",
                link.source.as_posix(),
                link.target.line,
                link.target.column,
            )
        )
    return tuple(found)


def _backslash_path(skill: Skill, analysis: SkillAnalysis) -> tuple[Finding, ...]:
    return tuple(
        Finding(
            f"path uses backslashes; write '{mention.target.as_posix()}'",
            mention.source.as_posix(),
            mention.line,
            mention.column,
        )
        for mention in analysis.backslash_mentions
    )


def _file_location(skill: Skill, analysis: SkillAnalysis) -> tuple[Finding, ...]:
    allowed = ", ".join(f"{name}/" for name in sorted(ALLOWED_DIR_NAMES))
    dev_only = analysis.graph.dev_only
    found: list[Finding] = []
    for file in skill.files:
        if file.path == SKILL_MD or is_legal_root(file.path) or file.path in dev_only:
            continue
        if file.path in analysis.codex.paths or file.path.parts[0] in ALLOWED_DIR_NAMES:
            continue
        found.append(
            Finding(
                f"file should sit under one of {allowed}",
                file.path.as_posix(),
            )
        )
    return tuple(found)


class FieldKind(Enum):
    TEXT = auto()
    FLAG = auto()
    STRING_MAP = auto()


@dataclass(frozen=True, slots=True)
class FieldRule:
    id: str
    severity: Severity
    key: str
    kind: FieldKind
    required: bool = False
    max_len: int | None = None


def _field_findings(skill: Skill, rule: FieldRule) -> tuple[Finding, ...]:
    document = skill.skill_md
    assert isinstance(document, SkillMdFenced)
    front = document.frontmatter
    assert isinstance(front, Frontmatter)
    field = front.field(rule.key)
    if isinstance(field, Missing):
        if not rule.required:
            return ()
        return (Finding(f"{rule.key} is required", SKILL_MD.as_posix(), front.open_line, 1),)
    if rule.kind is FieldKind.TEXT:
        return _text_field(skill, rule, field)
    if rule.kind is FieldKind.FLAG:
        return _flag_field(rule, field)
    return _map_field(rule, field)


def _text_field(
    skill: Skill,
    rule: FieldRule,
    field: Scalar | MappingValue | SequenceValue,
) -> tuple[Finding, ...]:
    if not _is_text_scalar(field):
        return (_at(field, _text_type_message(rule, field)),)
    text = field.value
    if text == "":
        return (_at(field, f"{rule.key} must be a non-empty string"),)
    if rule.max_len is not None and len(text) > rule.max_len:
        return (_at(field, f"{rule.key} must be at most {rule.max_len} characters"),)
    if rule.key == "name":
        return _name_value(skill, field, text)
    return ()


def _text_type_message(
    rule: FieldRule,
    field: Scalar | MappingValue | SequenceValue,
) -> str:
    if rule.key == "allowed-tools" and isinstance(field, SequenceValue):
        return "allowed-tools must be a space-separated string, not a YAML list"
    return f"{rule.key} must be a string"


def _name_value(skill: Skill, field: Scalar, text: str) -> tuple[Finding, ...]:
    if not is_skill_name(text):
        return (
            _at(
                field,
                f"name must match {NAME_PATTERN.pattern} and be at most {NAME_MAX} characters",
            ),
        )
    if text != skill.directory_name:
        return (
            _at(
                field,
                f"name '{text}' must equal the directory name '{skill.directory_name}'",
            ),
        )
    return ()


def _flag_field(
    rule: FieldRule,
    field: Scalar | MappingValue | SequenceValue,
) -> tuple[Finding, ...]:
    if isinstance(field, Scalar) and field.kind is ScalarKind.BOOL:
        return ()
    return (_at(field, f"{rule.key} must be true or false"),)


def _map_field(
    rule: FieldRule,
    field: Scalar | MappingValue | SequenceValue,
) -> tuple[Finding, ...]:
    if not isinstance(field, MappingValue):
        return (_at(field, f"{rule.key} must be a mapping"),)
    found: list[Finding] = []
    for entry in field.entries:
        if not isinstance(entry.key, str):
            found.append(
                Finding(
                    f"{rule.key} keys must be strings",
                    SKILL_MD.as_posix(),
                    entry.key_line,
                    entry.key_column,
                )
            )
            continue
        value = entry.value
        if isinstance(value, dict):
            found.append(_entry(entry, f"{rule.key}.{entry.key} must be a string, not a mapping"))
        elif isinstance(value, list):
            found.append(_entry(entry, f"{rule.key}.{entry.key} must be a string, not a list"))
        elif isinstance(value, bool):
            found.append(_entry(entry, f"{rule.key}.{entry.key} must be a string, not a boolean"))
        elif isinstance(value, int | float):
            found.append(_entry(entry, f"{rule.key}.{entry.key} must be a string; quote the value"))
        elif value is None:
            found.append(_entry(entry, f"{rule.key}.{entry.key} must be a string, not null"))
        elif not isinstance(value, str):
            found.append(_entry(entry, f"{rule.key}.{entry.key} must be a string"))
    return tuple(found)


def _entry(entry: MappingEntry, message: str) -> Finding:
    return Finding(message, SKILL_MD.as_posix(), entry.value_line, entry.value_column)


type SkillRule = FixedRule | AnalysisRule | FieldRule | MarkdownRule | ScanFailureRule


RULES: tuple[SkillRule, ...] = (
    FixedRule("skill.skill-md-exists", Severity.ERROR, Needs.ALWAYS, _skill_md_exists),
    FixedRule("skill.frontmatter", Severity.ERROR, Needs.TEXT, _frontmatter),
    FixedRule("skill.dir-name", Severity.ERROR, Needs.ALWAYS, _dir_name),
    FieldRule(
        "skill.name", Severity.ERROR, "name", FieldKind.TEXT, required=True, max_len=NAME_MAX
    ),
    FixedRule("skill.name-reserved", Severity.ERROR, Needs.MAPPING, _name_reserved),
    FieldRule(
        "skill.description",
        Severity.ERROR,
        "description",
        FieldKind.TEXT,
        required=True,
        max_len=DESCRIPTION_MAX,
    ),
    FixedRule("skill.description-xml", Severity.ERROR, Needs.MAPPING, _description_xml),
    FieldRule(
        "skill.compatibility",
        Severity.ERROR,
        "compatibility",
        FieldKind.TEXT,
        max_len=COMPATIBILITY_MAX,
    ),
    FieldRule("skill.license", Severity.ERROR, "license", FieldKind.TEXT),
    FieldRule("skill.allowed-tools", Severity.ERROR, "allowed-tools", FieldKind.TEXT),
    FieldRule("skill.metadata", Severity.ERROR, "metadata", FieldKind.STRING_MAP),
    FieldRule(
        "skill.disable-model-invocation",
        Severity.ERROR,
        "disable-model-invocation",
        FieldKind.FLAG,
    ),
    FixedRule("skill.ascii", Severity.ERROR, Needs.MAPPING, _ascii),
    FixedRule("skill.unknown-key", Severity.ERROR, Needs.MAPPING, _unknown_key),
    FixedRule("skill.body-empty", Severity.WARN, Needs.FENCED, _body_empty),
    FixedRule("skill.body-lines", Severity.ERROR, Needs.FENCED, _body_lines),
    FixedRule("skill.text-lines", Severity.WARN, Needs.ALWAYS, _text_lines),
    AnalysisRule("skill.unreachable", Severity.ERROR, Needs.TEXT, _unreachable),
    AnalysisRule("skill.dev-only", Severity.INFO, Needs.ALWAYS, _dev_only),
    AnalysisRule("skill.hop-depth", Severity.WARN, Needs.TEXT, _hop_depth),
    AnalysisRule("skill.link-target", Severity.WARN, Needs.ALWAYS, _link_target),
    AnalysisRule("skill.cross-skill-link", Severity.INFO, Needs.ALWAYS, _cross_skill_link),
    AnalysisRule("skill.self-reference", Severity.WARN, Needs.ALWAYS, _self_reference),
    AnalysisRule("skill.file-location", Severity.INFO, Needs.ALWAYS, _file_location),
    AnalysisRule("skill.backslash-path", Severity.WARN, Needs.ALWAYS, _backslash_path),
    *_MARKDOWN_RULES,
    ScanFailureRule("skill.markdown-scan", Severity.WARN),
)

VALIDATE_RULES: tuple[SkillRule, ...] = (
    FixedRule("validate.evals", Severity.WARN, Needs.ALWAYS, evals),
    AnalysisRule("validate.file-name", Severity.INFO, Needs.ALWAYS, file_name),
    FixedRule("validate.name-generic", Severity.WARN, Needs.MAPPING, name_generic),
    AnalysisRule(
        "validate.script-dependencies",
        Severity.WARN,
        Needs.ALWAYS,
        script_dependencies,
    ),
    AnalysisRule("validate.script-intent", Severity.INFO, Needs.ALWAYS, script_intent),
    FixedRule("validate.time-sensitive", Severity.INFO, Needs.ALWAYS, time_sensitive),
    FixedRule("validate.skill-md-tokens", Severity.WARN, Needs.FENCED, skill_md_tokens),
    AnalysisRule("validate.reference-depth", Severity.INFO, Needs.ALWAYS, reference_depth),
    FixedRule("validate.reference-toc", Severity.INFO, Needs.ALWAYS, reference_toc),
    FixedRule(
        "validate.description-vague",
        Severity.WARN,
        Needs.MAPPING,
        description_vague,
    ),
    FixedRule(
        "validate.description-when",
        Severity.WARN,
        Needs.MAPPING,
        description_when,
    ),
    FixedRule(
        "validate.description-person",
        Severity.WARN,
        Needs.MAPPING,
        description_person,
    ),
)


def _invoke(
    skill: Skill,
    rule: FixedRule | AnalysisRule | FieldRule,
    analysis: SkillAnalysis | None,
) -> tuple[Finding, ...]:
    needs = Needs.MAPPING if isinstance(rule, FieldRule) else rule.needs
    if not needs.met(skill):
        return ()
    if isinstance(rule, AnalysisRule):
        assert analysis is not None
        return rule.check(skill, analysis)
    if isinstance(rule, FixedRule):
        return rule.check(skill)
    return _field_findings(skill, rule)


@dataclass(frozen=True, slots=True)
class CollectionFinding:
    skill: str
    finding: Finding


@dataclass(frozen=True, slots=True)
class CollectionRule:
    id: str
    severity: Severity
    check: Callable[[Sequence[Skill]], tuple[CollectionFinding, ...]]


def duplicate_name(skills: Sequence[Skill]) -> tuple[CollectionFinding, ...]:
    groups: dict[str, list[tuple[Skill, Scalar[str]]]] = {}
    for skill in skills:
        name_field = skill.frontmatter_text("name")
        if name_field is None or not name_field.value:
            continue
        groups.setdefault(name_field.value, []).append((skill, name_field))
    found: list[CollectionFinding] = []
    for name, members in groups.items():
        if len(members) < 2:
            continue
        for skill, field in members:
            found.append(
                CollectionFinding(
                    skill.display_root,
                    Finding(
                        f"name '{name}' is duplicated",
                        SKILL_MD.as_posix(),
                        field.line,
                        field.column,
                    ),
                )
            )
    return tuple(found)


COLLECTION_RULES: tuple[CollectionRule, ...] = (
    CollectionRule("validate.duplicate-name", Severity.WARN, duplicate_name),
)

# Reported by the target checks, the Codex manifest check and the builder.
HOST_RULE_IDS = (
    "target.omitted",
    "target.link-detail",
    "target.boolean",
    "pi.allowed-tools",
    "claude-code.invocation",
    "claude-code.context",
    "claude-code.agent",
    "claude-code.background",
    "claude-code.effort",
    "claude-code.shell",
    "claude-code.listing",
    "claude-code.hooks",
    "codex.manifest",
    "codex.icon",
)
BUILD_RULE_IDS = (
    "build.duplicate-name",
    "build.unreadable-file",
    "build.link-span",
    "build.output",
)
# The builder reads these parts of a skill, so `build` reports them even when ignored.
STRUCTURAL_RULE_IDS = frozenset(
    {
        "skill.skill-md-exists",
        "skill.frontmatter",
        "skill.dir-name",
        "skill.unknown-key",
        "codex.manifest",
        "codex.icon",
        *BUILD_RULE_IDS,
        *(rule.id for rule in RULES if isinstance(rule, FieldRule)),
    }
)


def rule_ids() -> frozenset[str]:
    """Every rule id the linter, validator, target checks and builder can report."""
    return frozenset(
        {
            *(rule.id for rule in (*RULES, *VALIDATE_RULES, *COLLECTION_RULES)),
            *HOST_RULE_IDS,
            *BUILD_RULE_IDS,
        }
    )


def lint_skill(
    skill: Skill,
    *,
    codex: bool = False,
    targets: Sequence[Target] = (),
    available_skills: Sequence[str] = (),
) -> Report:
    selected = tuple(dict.fromkeys(Target(target) for target in targets))
    if codex and Target.CODEX not in selected:
        selected += (Target.CODEX,)
    return check_skill(
        skill, validate=False, targets=selected, available=frozenset(available_skills)
    )[0]


def validate_skill(skill: Skill) -> Report:
    return _run_skill_rules(skill, VALIDATE_RULES)


def check_skill(
    skill: Skill, *, validate: bool, targets: tuple[Target, ...], available: frozenset[str]
) -> tuple[Report, SkillAnalysis]:
    analysis = analyze(skill)
    rules = (*RULES, *VALIDATE_RULES) if validate else RULES
    report = _run_skill_rules(skill, rules, analysis=analysis)
    if targets:
        report = Report(
            (
                *report.diagnostics,
                *check_settings(skill, targets),
                *check_links(skill, analysis, targets, available),
            )
        )
    return report, analysis


def check_skills(
    skills: Sequence[Skill],
    *,
    validate: bool,
    targets: tuple[Target, ...],
    available: frozenset[str],
) -> list[tuple[Report, SkillAnalysis]]:
    """Check each skill, in parallel when Markdown scans may use more than one worker."""

    def check(skill: Skill) -> tuple[Report, SkillAnalysis]:
        return check_skill(skill, validate=validate, targets=targets, available=available)

    # Most of a run is spent waiting on Markdown scans, which run in child processes.
    workers = min(len(skills), worker_limit())
    if workers < 2:
        return [check(skill) for skill in skills]
    with ThreadPoolExecutor(workers) as threads:
        return list(threads.map(check, skills))


def validate_collection(skills: Sequence[Skill]) -> Report:
    seen: set[str] = set()
    diagnostics: list[Diagnostic] = []
    for rule in COLLECTION_RULES:
        if rule.id in seen:
            raise KeyError(rule.id)
        seen.add(rule.id)
        for item in rule.check(skills):
            diagnostics.extend(_stamp(item.skill, rule.id, rule.severity, (item.finding,)))
    return Report(tuple(diagnostics))


def _run_skill_rules(
    skill: Skill, rules: tuple[SkillRule, ...], *, analysis: SkillAnalysis | None = None
) -> Report:
    seen: set[str] = set()
    diagnostics: list[Diagnostic] = []
    markdown_rules: list[MarkdownRule] = []
    failure_rule: ScanFailureRule | None = None
    if analysis is None and any(isinstance(rule, AnalysisRule) for rule in rules):
        analysis = analyze(skill)
    if analysis is not None:
        diagnostics.extend(analysis.codex.diagnostics)
    for rule in rules:
        if rule.id in seen:
            raise KeyError(rule.id)
        seen.add(rule.id)
        if isinstance(rule, MarkdownRule):
            markdown_rules.append(rule)
            continue
        if isinstance(rule, ScanFailureRule):
            failure_rule = rule
            continue
        diagnostics.extend(
            _stamp(skill.display_root, rule.id, rule.severity, _invoke(skill, rule, analysis))
        )
    if markdown_rules:
        diagnostics.extend(_markdown_diagnostics(skill, tuple(markdown_rules), failure_rule))
    return Report(tuple(diagnostics))


def _markdown_diagnostics(
    skill: Skill,
    rules: tuple[MarkdownRule, ...],
    failure_rule: ScanFailureRule | None,
) -> tuple[Diagnostic, ...]:
    result = scan_markdown(skill, tuple(rule.markdown_id for rule in rules))
    found: list[Diagnostic] = []
    if result.failures:
        if failure_rule is None:
            raise KeyError("skill.markdown-scan")
        for path in result.failures:
            found.extend(
                _stamp(
                    skill.display_root,
                    failure_rule.id,
                    failure_rule.severity,
                    (Finding("markdown scan failed", path),),
                )
            )
    by_id = {rule.markdown_id: rule for rule in rules}
    for hit in result.hits:
        rule = by_id.get(hit.markdown_id)
        if rule is None:
            raise KeyError(hit.markdown_id)
        found.extend(_stamp(skill.display_root, rule.id, rule.severity, (hit.finding,)))
    return tuple(found)


def _stamp(
    display_root: str,
    rule_id: str,
    severity: Severity,
    findings: tuple[Finding, ...],
) -> tuple[Diagnostic, ...]:
    return tuple(
        Diagnostic(
            severity,
            rule_id,
            display_root,
            finding.path,
            finding.line,
            finding.column,
            finding.message,
        )
        for finding in findings
    )
