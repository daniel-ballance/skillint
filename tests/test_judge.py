from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from skillint import Report, Severity, judge, load_skill, validate_collection, validate_skill
from skillint._judge import (
    Answer,
    Ask,
    AskKey,
    Choice,
    ChoiceAnswer,
    Noul,
    NoulAnswer,
    Question,
    Reply,
    Score,
    ScoreAnswer,
)

JUDGE_FIXTURES = Path(__file__).parent / "judge-fixtures"


class CannedOracle:
    def __init__(self, answers: dict[str, dict[str, Answer]]) -> None:
        self._answers = answers

    @staticmethod
    def from_file(path: Path) -> CannedOracle:
        raw = json.loads(path.read_text())
        parsed = {
            skill: {key: _answer(value) for key, value in questions.items()}
            for skill, questions in raw.items()
        }
        return CannedOracle(parsed)

    def answer(self, asks: Sequence[Ask]) -> dict[AskKey, Reply]:
        replies: dict[AskKey, Reply] = {}
        for ask in asks:
            listed = self._answers.get(Path(ask.subject).name, {})
            filled = {
                key: listed.get(key, _uncertain(question))
                for key, question in ask.questions.items()
            }
            replies[ask.key] = _answered(filled)
        return replies


def _answer(value: dict[str, object]) -> Answer:
    if "noul" in value:
        noul = value["noul"]
        assert isinstance(noul, int | float)
        return NoulAnswer(float(noul))
    if "score" in value:
        score = value["score"]
        levels = value["levels"]
        confidence = value["confidence"]
        assert isinstance(score, int | float)
        assert isinstance(levels, int)
        assert isinstance(confidence, int | float)
        return ScoreAnswer(float(score), levels, float(confidence))
    if "choice" in value:
        choice = value["choice"]
        assert isinstance(choice, dict)
        return ChoiceAnswer({str(key): float(item) for key, item in choice.items()})
    raise ValueError(value)


def _uncertain(question: Question) -> Answer:
    if isinstance(question, Noul):
        return NoulAnswer(0.5)
    if isinstance(question, Score):
        return ScoreAnswer(0.0, len(question.levels), 0.0)
    if isinstance(question, Choice):
        return ChoiceAnswer({})
    raise TypeError(type(question))


def _answered(answers: dict[str, Answer]):
    from skillint._judge import Answered

    return Answered(answers)


def _cases() -> list[Path]:
    return sorted(path for path in JUDGE_FIXTURES.iterdir() if path.is_dir())


def _lines(report: Report, case: Path) -> list[str]:
    lines = []
    for item in report.diagnostics:
        location = item.path
        if item.line is not None:
            location = f"{location}:{item.line}"
            if item.column is not None:
                location = f"{location}:{item.column}"
        if item.skill:
            skill = Path(item.skill).resolve().relative_to(case.resolve()).as_posix()
            lines.append(f"{item.severity.name} {item.rule_id} {skill} {location}".rstrip())
        else:
            lines.append(f"{item.severity.name} {item.rule_id} {location}".rstrip())
    return lines


def _validated(case: Path):
    skills = [load_skill(path) for path in sorted(path for path in case.iterdir() if path.is_dir())]
    diagnostics = [item for skill in skills for item in validate_skill(skill).diagnostics]
    diagnostics.extend(validate_collection(skills).diagnostics)
    return skills, Report(tuple(diagnostics))


@pytest.mark.parametrize("case", _cases(), ids=lambda path: path.name)
def test_judge_fixture(case: Path) -> None:
    skills, base = _validated(case)
    report = judge(skills, into=base, oracle=CannedOracle.from_file(case / "answers.json"))
    assert _lines(report, case) == (case / "expected").read_text().splitlines()


def test_judge_adds_only_info_and_keeps_errors() -> None:
    for case in _cases():
        skills, base = _validated(case)
        report = judge(skills, into=base, oracle=CannedOracle.from_file(case / "answers.json"))
        assert [item for item in report.diagnostics if item.severity is Severity.ERROR] == [
            item for item in base.diagnostics if item.severity is Severity.ERROR
        ]
        added = [item for item in report.diagnostics if item not in base.diagnostics]
        assert all(
            item.severity is Severity.INFO and item.rule_id.startswith("judge.") for item in added
        )


def test_question_wording_is_pinned() -> None:
    from skillint._judge import wording_digest

    assert wording_digest() == "b1180f637749ba711ed9a785337cab96c579de7aac0df731c5c47d2d960456a9", (
        "Judge question wording changed (invalidates jev-1.14.0 calibration and answer cache keys). "
        "If intentional, recalibrate and update this pinned digest."
    )


def test_every_judge_rule_appears_in_a_fixture() -> None:
    from skillint._judge import judge_rule_ids

    text = "\n".join(path.read_text() for path in JUDGE_FIXTURES.glob("*/expected"))
    missing = [rule_id for rule_id in judge_rule_ids() if rule_id not in text]
    assert missing == [], (
        f"Judge rules missing fixture coverage in tests/judge-fixtures/<case>/expected: {missing}"
    )


def test_an_answer_of_the_wrong_kind_counts_as_no_answer(tmp_path) -> None:
    from skillint import Report, judge, load_skill, validate_skill
    from skillint._judge_types import Answered, ChoiceAnswer, NoulAnswer, ScoreAnswer

    for name in ("alpha", "beta"):
        root = tmp_path / name
        root.mkdir()
        (root / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Formats SQL queries for {name}.\n---\n# Demo\n\nBody.\n"
        )
    skills = [load_skill(tmp_path / "alpha"), load_skill(tmp_path / "beta")]
    before = Report(tuple(item for skill in skills for item in validate_skill(skill).diagnostics))

    class Confused:
        """Answers every question with the same answer, whatever its kind."""

        def __init__(self, wrong) -> None:
            self.wrong = wrong
            self.asked = 0

        def answer(self, asks):
            self.asked += len(asks)
            return {ask.key: Answered({key: self.wrong for key in ask.questions}) for ask in asks}

    regex = {(item.skill, item.rule_id) for item in before.diagnostics}
    for wrong in (NoulAnswer(0.9), ScoreAnswer(1.0, 3, 0.9), ChoiceAnswer({"beta": 1.0})):
        oracle = Confused(wrong)
        after = judge(skills, into=before, oracle=oracle)
        assert oracle.asked
        # Nothing raises, and no judge finding is built from an answer of the wrong kind.
        judged = {(item.skill, item.rule_id) for item in after.diagnostics} - regex
        assert all(rule_id.startswith(("judge.", "validate.")) for _, rule_id in judged)


def test_sdk_answers_are_validated_like_cached_ones() -> None:
    from types import SimpleNamespace

    from skillint._judge_types import ScoreAnswer, answer_from_sdk

    def sdk(**fields):
        return SimpleNamespace(**fields)

    assert answer_from_sdk(sdk(type="score", score=1, legend=["a", "b"], confidence=0.5)) == (
        ScoreAnswer(1.0, 2, 0.5)
    )
    for broken in (
        sdk(type="score", score=1, legend=["only"], confidence=0.5),
        sdk(type="score", score=1, legend=None, confidence=0.5),
        sdk(type="score", score="high", legend=["a", "b"], confidence=0.5),
        sdk(type="noul", noul=1.5),
        sdk(type="noul"),
        sdk(type="choice", probabilities=None),
        sdk(type="choice", probabilities={"a": "likely"}),
        sdk(type="other"),
    ):
        assert answer_from_sdk(broken) is None


def test_score_answer_fraction_normalizes_by_levels_minus_one() -> None:
    assert ScoreAnswer(1.0, 4, 0.9).fraction() == pytest.approx(1 / 3)
    assert ScoreAnswer(1.0, 2, 0.9).fraction() == 1.0


def test_verdict_rounds_confidence_to_ten_decimals() -> None:
    from skillint._judge import Signal, Threshold, Verdict, verdict

    threshold = Threshold(0.8)
    assert verdict(Signal(0.9, 0.5 - 4e-11), threshold) is Verdict.FLAG
    assert verdict(Signal(0.9, 0.5 - 4e-10), threshold) is Verdict.UNCERTAIN
