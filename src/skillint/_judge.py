from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import PurePosixPath

from skillint._judge_types import (
    MODEL as MODEL,
)
from skillint._judge_types import (
    Answer as Answer,
)
from skillint._judge_types import (
    Answered,
    Ask,
    AskKey,
    Json,
    Noul,
    Oracle,
    Part,
    Question,
    Reply,
    Score,
    Subject,
    Text,
    Unavailable,
    _canonical_json,
    _fits,
    wire,
)
from skillint._judge_types import (
    Choice as Choice,
)
from skillint._judge_types import (
    ChoiceAnswer as ChoiceAnswer,
)
from skillint._judge_types import (
    NoulAnswer as NoulAnswer,
)
from skillint._judge_types import (
    ScoreAnswer as ScoreAnswer,
)
from skillint._model import (
    SKILL_MD,
    Diagnostic,
    Finding,
    Report,
    Severity,
    Skill,
    SkillMdFenced,
)
from skillint._overlap import (
    OverlapCheck,
    OverlapPlanKey,
    overlap_verdicts,
    plan_rank,
    plan_verify,
)
from skillint._rules import _stamp


@dataclass(frozen=True, slots=True)
class Signal:
    p_problem: float
    confidence: float | None


@dataclass(frozen=True, slots=True)
class Threshold:
    flag_at: float
    pass_at: float = 0.3
    min_confidence: float = 0.5


class Verdict(Enum):
    FLAG = auto()
    PASS = auto()
    UNCERTAIN = auto()


def verdict(signal: Signal, threshold: Threshold) -> Verdict:
    # 1 - 0.7 is 0.30000000000000004. Round so the decimal cut is the comparison.
    problem = round(signal.p_problem, 10)
    confidence = None if signal.confidence is None else round(signal.confidence, 10)
    if confidence is not None and confidence < threshold.min_confidence:
        return Verdict.UNCERTAIN
    if problem >= threshold.flag_at:
        return Verdict.FLAG
    if problem <= threshold.pass_at:
        return Verdict.PASS
    return Verdict.UNCERTAIN


type Combiner = Callable[[Answered], Signal]


def no_is_problem(key: str) -> Combiner:
    return lambda answers: Signal(1 - answers.yes(key), None)


def workflow_without_checklist(answers: Answered) -> Signal:
    return Signal(answers.yes("workflow_complex") * (1 - answers.yes("workflow_checklist")), None)


def level_is_problem(key: str, *, low: bool) -> Combiner:
    def signal(answers: Answered) -> Signal:
        answer = answers.score(key)
        fraction = answer.fraction()
        return Signal(1 - fraction if low else fraction, answer.confidence)

    return signal


class Reads(Enum):
    DESCRIPTION = auto()
    BODY = auto()


@dataclass(frozen=True, slots=True)
class SkillAskKey:
    skill: str
    reads: Reads


@dataclass(frozen=True, slots=True)
class SkillCheck:
    id: str
    reads: Reads
    questions: Mapping[str, Question]
    signal: Combiner
    threshold: Threshold
    message: str
    supersedes: str | None = None


JUDGE_CHECKS: tuple[SkillCheck | OverlapCheck, ...] = (
    SkillCheck(
        id="judge.description-when",
        reads=Reads.DESCRIPTION,
        questions={
            "desc_when": Noul(
                instructions=(
                    "Besides saying what the skill does, does `description` say when the skill "
                    "should be used, meaning which user requests or situations should trigger it?"
                ),
                yes=(
                    "Has a trigger, such as 'Use when the user asks for X', 'Use for requests "
                    "that mention .xlsx files', or 'Triggers on: review this PR'."
                ),
                no=(
                    "Only states what the skill does, such as 'Processes Excel files and "
                    "generates reports', with no request or situation that should trigger it."
                ),
            ),
        },
        signal=no_is_problem("desc_when"),
        threshold=Threshold(flag_at=0.7),
        message="description does not say when to use the skill. Add a trigger such as 'Use when ...'",
        supersedes="validate.description-when",
    ),
    SkillCheck(
        id="judge.description-vague",
        reads=Reads.DESCRIPTION,
        questions={
            "desc_specific": Score(
                instructions="How specific is `description` about what the skill does?",
                levels=(
                    "Generic. A broad verb and object with no concrete action, such as 'Helps "
                    "with documents' or 'Does stuff with files'.",
                    "Names a domain and a general action, but no specific operations, inputs, "
                    "or outputs.",
                    "Names specific operations, inputs, or outputs, such as 'Extract text and "
                    "tables from PDF files, fill forms, merge documents'.",
                ),
            ),
        },
        signal=level_is_problem("desc_specific", low=True),
        threshold=Threshold(flag_at=0.7),
        message="description names no specific operation, input, or output",
        supersedes="validate.description-vague",
    ),
    SkillCheck(
        id="judge.concise",
        reads=Reads.BODY,
        questions={
            "conciseness": Score(
                instructions=(
                    "How much of `body` explains general knowledge that a capable AI assistant "
                    "already has, such as what a file format is, how to install a library, or "
                    "why a common practice matters, instead of giving task-specific instructions?"
                ),
                levels=(
                    "None. Every part of `body` gives task-specific instructions, commands, "
                    "rules, or facts.",
                    "A sentence or two restates general knowledge. The rest is task-specific.",
                    "A paragraph or more explains general knowledge, such as what a file format "
                    "is, how to install a library, or why a common library is a good choice.",
                    "Most of `body` explains general knowledge or background rather than what "
                    "to do.",
                ),
            ),
        },
        signal=level_is_problem("conciseness", low=False),
        threshold=Threshold(flag_at=0.5),
        message="body explains general knowledge the model already has",
    ),
    SkillCheck(
        id="judge.workflow-checklist",
        reads=Reads.BODY,
        questions={
            "workflow_complex": Noul(
                instructions="Does `body` describe a workflow of three or more steps that must be done in order?"
            ),
            "workflow_checklist": Noul(
                instructions=(
                    "Does `body` give a checklist, with items such as '- [ ] Step 1', that the "
                    "assistant can copy and tick off while it works?"
                )
            ),
        },
        signal=workflow_without_checklist,
        threshold=Threshold(flag_at=0.85),
        message="body has an ordered workflow of three or more steps and no checklist to copy",
    ),
    OverlapCheck(
        id="judge.description-overlap",
        rank_key="which",
        rank=(
            "Which option covers the same job as `skill`, so that one user request could "
            "reasonably trigger either?"
        ),
        none_label="none_of_these",
        none_option="No option covers the same job as `skill`.",
        verify=(
            "Could one user request reasonably trigger both `skill` and `candidate`, because "
            "they do the same job?"
        ),
        shortlist=3,
        min_rank_probability=0.05,
        excerpt_chars=700,
        flag_at=0.7,
        message="description competes with '{other}' for the same requests",
    ),
)


def judge(skills: Sequence[Skill], *, into: Report, oracle: Oracle | None = None) -> Report:
    subjects = tuple(item for item in (_subject(skill) for skill in skills) if item is not None)
    if not subjects:
        return into
    if oracle is None:
        from skillint._jev import jev_oracle

        oracle = jev_oracle()
    planned: dict[SkillAskKey, Ask] = {}
    batch: list[Ask] = []
    for subject in subjects:
        for reads, ask in _skill_asks(subject).items():
            planned[SkillAskKey(subject.skill, reads)] = ask
            batch.append(ask)
    overlap_checks = _overlap_checks()
    rank: dict[OverlapPlanKey, tuple[Ask, ...]] = {}
    for key, asks in plan_rank(subjects, overlap_checks):
        rank[key] = asks
        batch.extend(asks)
    batch, skipped = _fitting(batch)
    replies = dict(oracle.answer(batch)) if batch else {}
    verify: dict[OverlapPlanKey, Ask] = {}
    second: list[Ask] = []
    for key, ask in plan_verify(subjects, overlap_checks, rank, replies):
        verify[key] = ask
        second.append(ask)
    second, skipped_later = _fitting(second)
    skipped.extend(skipped_later)
    if second:
        replies.update(oracle.answer(second))
    found, superseded = _skill_verdicts(subjects, planned, replies)
    for check in overlap_checks:
        found.extend(overlap_verdicts(subjects, check, verify, replies))
    found.extend(_skip_notes(subjects, skipped))
    found.extend(_run_notes(replies))
    kept = tuple(item for item in into.diagnostics if (item.skill, item.rule_id) not in superseded)
    return Report((*kept, *found))


def judge_rule_ids() -> tuple[str, ...]:
    return tuple(check.id for check in JUDGE_CHECKS) + ("judge.skipped",)


def wording_digest() -> str:
    rows: list[Json] = []
    for check in JUDGE_CHECKS:
        if isinstance(check, SkillCheck):
            rows.append(
                {
                    "id": check.id,
                    "questions": {key: wire(question) for key, question in check.questions.items()},
                }
            )
        else:
            rows.append(
                {
                    "id": check.id,
                    "rank": check.rank,
                    "none": check.none_option,
                    "verify": check.verify,
                }
            )
    return hashlib.sha256(_canonical_json(rows).encode()).hexdigest()


def _run_notes(replies: Mapping[AskKey, Reply]) -> list[Diagnostic]:
    unavailable = [reply for reply in replies.values() if isinstance(reply, Unavailable)]
    if not unavailable:
        return []
    reason = next((item for item in unavailable if item.stops_the_run), unavailable[0])
    message = f"model-judged checks skipped for {len(unavailable)} of {len(replies)} requests: {reason.note}"
    return list(_stamp("", "judge.skipped", Severity.INFO, (Finding(message, ""),)))


def _fitting(asks: Sequence[Ask]) -> tuple[list[Ask], list[Ask]]:
    kept: list[Ask] = []
    skipped: list[Ask] = []
    for ask in asks:
        if _fits(ask):
            kept.append(ask)
        else:
            skipped.append(ask)
    return kept, skipped


def _skip_notes(subjects: Sequence[Subject], skipped: Sequence[Ask]) -> list[Diagnostic]:
    by_skill = {subject.skill: subject for subject in subjects}
    seen: set[tuple[str, Part]] = set()
    found: list[Diagnostic] = []
    for ask in skipped:
        part = ask.part
        assert part is not None
        if (ask.subject, part) in seen:
            continue
        seen.add((ask.subject, part))
        subject = by_skill[ask.subject]
        text = (
            subject.body if part is Part.BODY and subject.body is not None else subject.description
        )
        message = f"model-judged {part.value} skipped: {Unavailable.TOO_LARGE.note}"
        found.extend(
            _stamp(
                subject.skill,
                "judge.skipped",
                Severity.INFO,
                (Finding(message, SKILL_MD.as_posix(), text.line, text.column),),
            )
        )
    return found


def _subject(skill: Skill) -> Subject | None:
    field = skill.frontmatter_text("description")
    if field is None or not field.value:
        return None
    document = skill.skill_md
    body = None
    if isinstance(document, SkillMdFenced) and document.body.strip():
        body = Text(document.body.strip(), document.body_start_line, 1)
    name_field = skill.frontmatter_text("name")
    name = name_field.value if name_field is not None and name_field.value else None
    return Subject(skill.display_root, name, Text(field.value, field.line, field.column), body)


def _skill_checks() -> tuple[SkillCheck, ...]:
    return tuple(check for check in JUDGE_CHECKS if isinstance(check, SkillCheck))


def _skill_asks(subject: Subject) -> dict[Reads, Ask]:
    grouped: dict[Reads, dict[str, Question]] = {}
    for check in _skill_checks():
        if check.reads is Reads.BODY and subject.body is None:
            continue
        bucket = grouped.setdefault(check.reads, {})
        for key, question in check.questions.items():
            if key in bucket:
                raise KeyError(key)
            bucket[key] = question
    asks: dict[Reads, Ask] = {}
    for reads, questions in grouped.items():
        if reads is Reads.DESCRIPTION:
            state: dict[str, Json] = {"description": subject.description.value}
            part = Part.DESCRIPTION
        else:
            assert subject.body is not None
            state = _body_state(subject)
            part = Part.BODY
        asks[reads] = Ask(subject.skill, state, questions, part)
    return asks


def _body_state(subject: Subject) -> dict[str, Json]:
    assert subject.body is not None
    return {
        "name": subject.name or PurePosixPath(subject.skill).name,
        "description": subject.description.value,
        "body": subject.body.value,
    }


def _skill_verdicts(
    subjects: Sequence[Subject],
    asks: Mapping[SkillAskKey, Ask],
    replies: Mapping[AskKey, Reply],
) -> tuple[list[Diagnostic], frozenset[tuple[str, str]]]:
    found: list[Diagnostic] = []
    superseded: set[tuple[str, str]] = set()
    for subject in subjects:
        for check in _skill_checks():
            ask = asks.get(SkillAskKey(subject.skill, check.reads))
            if ask is None:
                continue
            reply = replies.get(ask.key)
            if not isinstance(reply, Answered):
                continue
            # A cached or returned answer of the wrong kind counts as no answer.
            if not reply.fits(check.questions):
                continue
            decision = verdict(check.signal(reply), check.threshold)
            if decision is Verdict.FLAG:
                text = subject.description if check.reads is Reads.DESCRIPTION else subject.body
                assert text is not None
                found.extend(
                    _stamp(
                        subject.skill,
                        check.id,
                        Severity.INFO,
                        (Finding(check.message, SKILL_MD.as_posix(), text.line, text.column),),
                    )
                )
            if decision is not Verdict.UNCERTAIN and check.supersedes is not None:
                superseded.add((subject.skill, check.supersedes))
    return found, frozenset(superseded)


def _overlap_checks() -> tuple[OverlapCheck, ...]:
    return tuple(check for check in JUDGE_CHECKS if isinstance(check, OverlapCheck))
