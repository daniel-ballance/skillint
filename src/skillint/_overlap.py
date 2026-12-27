from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

from skillint._judge_types import (
    Answered,
    Ask,
    AskKey,
    Choice,
    Noul,
    Part,
    Reply,
    Subject,
    _fits,
)
from skillint._model import SKILL_MD, Diagnostic, Finding, Severity
from skillint._rules import _stamp


@dataclass(frozen=True, slots=True)
class OverlapCheck:
    id: str
    rank_key: str
    rank: str
    none_label: str
    none_option: str
    verify: str
    shortlist: int
    min_rank_probability: float
    excerpt_chars: int
    flag_at: float
    message: str


@dataclass(frozen=True, slots=True)
class OverlapPlanKey:
    check_id: str
    skill: str


def plan_rank(
    subjects: Sequence[Subject], checks: Sequence[OverlapCheck]
) -> Iterator[tuple[OverlapPlanKey, tuple[Ask, ...]]]:
    for check in checks:
        for skill, asks in _rank_asks(subjects, check).items():
            yield OverlapPlanKey(check.id, skill), asks


def plan_verify(
    subjects: Sequence[Subject],
    checks: Sequence[OverlapCheck],
    rank: Mapping[OverlapPlanKey, tuple[Ask, ...]],
    replies: Mapping[AskKey, Reply],
) -> Iterator[tuple[OverlapPlanKey, Ask]]:
    for check in checks:
        for skill, ask in _verify_asks(subjects, check, rank, replies).items():
            yield OverlapPlanKey(check.id, skill), ask


def _overlap_pool(subjects: Sequence[Subject]) -> tuple[Subject, ...]:
    named = [subject for subject in subjects if subject.name]
    counts = Counter(subject.name for subject in named)
    return tuple(subject for subject in named if counts[subject.name] == 1)


def _rank_asks(subjects: Sequence[Subject], check: OverlapCheck) -> dict[str, tuple[Ask, ...]]:
    pool = tuple(sorted(_overlap_pool(subjects), key=lambda subject: subject.name or ""))
    if len(pool) < 2:
        return {}
    found: dict[str, tuple[Ask, ...]] = {}
    for me in pool:
        others = [subject for subject in pool if subject.skill != me.skill and subject.name]
        found[me.skill] = _rank_chunks(me, others, check)
    return found


def _rank_chunks(me: Subject, others: Sequence[Subject], check: OverlapCheck) -> tuple[Ask, ...]:
    ordered = sorted(others, key=lambda subject: subject.name or "")
    chunks: list[list[Subject]] = []
    current: list[Subject] = []
    for other in ordered:
        trial = [*current, other]
        if _fits(_rank_ask(me, trial, check)):
            current = trial
            continue
        if current:
            chunks.append(current)
        current = [other]
    if current:
        chunks.append(current)
    return tuple(_rank_ask(me, chunk, check) for chunk in chunks)


def _rank_ask(me: Subject, others: Sequence[Subject], check: OverlapCheck) -> Ask:
    options = {subject.name: subject.description.value for subject in others if subject.name}
    options[check.none_label] = check.none_option
    state = {"skill": {"name": me.name, "description": me.description.value}}
    return Ask(
        me.skill,
        state,
        {check.rank_key: Choice(check.rank, dict(sorted(options.items())))},
        Part.RANK,
    )


def _verify_asks(
    subjects: Sequence[Subject],
    check: OverlapCheck,
    rank: Mapping[OverlapPlanKey, tuple[Ask, ...]],
    replies: Mapping[AskKey, Reply],
) -> dict[str, Ask]:
    by_name = {subject.name: subject for subject in _overlap_pool(subjects)}
    by_skill = {subject.skill: subject for subject in subjects}
    found: dict[str, Ask] = {}
    for key, asks in rank.items():
        if key.check_id != check.id:
            continue
        skill = key.skill
        probabilities: dict[str, float] = {}
        for ask in asks:
            reply = replies.get(ask.key)
            fitted = reply.fit(ask.questions) if isinstance(reply, Answered) else None
            if fitted is None:
                continue
            offered = ask.questions[check.rank_key]
            options = offered.options if isinstance(offered, Choice) else {}
            for name, probability in fitted.choice(check.rank_key).probabilities.items():
                if name not in options or name == check.none_label or name not in by_name:
                    continue
                probabilities[name] = max(probabilities.get(name, 0.0), probability)
        ranked = sorted(probabilities.items(), key=lambda item: (-item[1], item[0]))
        shortlist = [
            name for name, probability in ranked if probability >= check.min_rank_probability
        ]
        shortlist = shortlist[: check.shortlist]
        if not shortlist:
            continue
        me = by_skill[skill]
        questions = {
            name: Noul(
                {
                    "question": check.verify,
                    "candidate": {
                        "name": name,
                        "description": by_name[name].description.value,
                        "excerpt": _excerpt(by_name[name], check.excerpt_chars),
                    },
                }
            )
            for name in shortlist
        }
        state = {
            "skill": {
                "name": me.name,
                "description": me.description.value,
                "excerpt": _excerpt(me, check.excerpt_chars),
            }
        }
        found[skill] = Ask(me.skill, state, questions, Part.VERIFY)
    return found


def _excerpt(subject: Subject, limit: int) -> str:
    if subject.body is None:
        return ""
    return subject.body.value[:limit]


def overlap_verdicts(
    subjects: Sequence[Subject],
    check: OverlapCheck,
    verify: Mapping[OverlapPlanKey, Ask],
    replies: Mapping[AskKey, Reply],
) -> list[Diagnostic]:
    by_name = {subject.name: subject for subject in subjects if subject.name}
    directed: dict[tuple[str, str], float] = {}
    for key, ask in verify.items():
        if key.check_id != check.id:
            continue
        reply = replies.get(ask.key)
        if not isinstance(reply, Answered):
            continue
        asker = next(subject for subject in subjects if subject.skill == key.skill)
        if asker.name is None:
            continue
        for other_name, question in ask.questions.items():
            fitted = reply.fit({other_name: question})
            if fitted is None:
                continue
            directed[(asker.name, other_name)] = fitted.yes(other_name)
    best: dict[tuple[str, str], float] = {}
    for (left_name, other), probability in directed.items():
        low, high = sorted((left_name, other))
        pair = (low, high)
        best[pair] = max(best.get(pair, 0.0), probability)
    found: list[Diagnostic] = []
    for (left, right), probability in best.items():
        if round(probability, 10) < check.flag_at:
            continue
        for name, other in ((left, right), (right, left)):
            subject = by_name[name]
            found.extend(
                _stamp(
                    subject.skill,
                    check.id,
                    Severity.INFO,
                    (
                        Finding(
                            check.message.format(other=other),
                            SKILL_MD.as_posix(),
                            subject.description.line,
                            subject.description.column,
                        ),
                    ),
                )
            )
    return found
