from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence, Sized
from dataclasses import dataclass
from enum import Enum
from typing import Protocol, TypeGuard

MODEL = "jev-1.14.0"
REQUEST_TOKEN_BUDGET = 28_000

type Json = str | int | float | bool | None | Mapping[str, Json] | Sequence[Json]


def _canonical_json(value: Json) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class Noul:
    instructions: Json
    yes: str | None = None
    no: str | None = None


@dataclass(frozen=True, slots=True)
class Score:
    instructions: str
    levels: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Choice:
    instructions: str
    options: Mapping[str, str]


type Question = Noul | Score | Choice


def wire(question: Question) -> dict[str, Json]:
    if isinstance(question, Noul):
        rendered: dict[str, Json] = {"type": "noul", "instructions": question.instructions}
        criteria: dict[str, Json] = {}
        if question.yes is not None:
            criteria["true"] = question.yes
        if question.no is not None:
            criteria["false"] = question.no
        if criteria:
            rendered["criteria"] = criteria
        return rendered
    if isinstance(question, Score):
        return {
            "type": "score",
            "instructions": question.instructions,
            "criteria": list(question.levels),
        }
    return {
        "type": "choice",
        "instructions": question.instructions,
        "criteria": dict(question.options),
    }


@dataclass(frozen=True, slots=True)
class NoulAnswer:
    p_yes: float

    def to_json_value(self) -> dict[str, Json]:
        return {"noul": self.p_yes}

    @staticmethod
    def from_json_value(value: Mapping[str, object]) -> NoulAnswer | None:
        if set(value) == {"noul"}:
            probability = value["noul"]
            if _unit(probability):
                return NoulAnswer(float(probability))
        return None

    @staticmethod
    def from_sdk(answer: object) -> NoulAnswer | None:
        return NoulAnswer.from_json_value({"noul": getattr(answer, "noul", None)})


@dataclass(frozen=True, slots=True)
class ScoreAnswer:
    score: float
    levels: int
    confidence: float

    def fraction(self) -> float:
        return self.score / (self.levels - 1)

    def to_json_value(self) -> dict[str, Json]:
        return {"score": self.score, "levels": self.levels, "confidence": self.confidence}

    @staticmethod
    def from_json_value(value: Mapping[str, object]) -> ScoreAnswer | None:
        if set(value) != {"score", "levels", "confidence"}:
            return None
        score = value["score"]
        levels = value["levels"]
        confidence = value["confidence"]
        if (
            _number(score)
            and isinstance(levels, int)
            and not isinstance(levels, bool)
            and levels >= 2
            and _unit(confidence)
        ):
            return ScoreAnswer(float(score), levels, float(confidence))
        return None

    @staticmethod
    def from_sdk(answer: object) -> ScoreAnswer | None:
        legend = getattr(answer, "legend", None)
        if not isinstance(legend, Sized):
            return None
        levels = len(legend)
        return ScoreAnswer.from_json_value(
            {
                "score": getattr(answer, "score", None),
                "levels": levels,
                "confidence": getattr(answer, "confidence", None),
            }
        )


@dataclass(frozen=True, slots=True)
class ChoiceAnswer:
    probabilities: Mapping[str, float]

    def to_json_value(self) -> dict[str, Json]:
        return {"choice": dict(self.probabilities)}

    @staticmethod
    def from_json_value(value: Mapping[str, object]) -> ChoiceAnswer | None:
        choice = value.get("choice") if set(value) == {"choice"} else None
        if (
            isinstance(choice, dict)
            and choice
            and all(
                isinstance(name, str) and _number(probability)
                for name, probability in choice.items()
            )
        ):
            return ChoiceAnswer({name: float(probability) for name, probability in choice.items()})
        return None

    @staticmethod
    def from_sdk(answer: object) -> ChoiceAnswer | None:
        probabilities = getattr(answer, "probabilities", None)
        if not isinstance(probabilities, Mapping):
            return None
        return ChoiceAnswer.from_json_value({"choice": dict(probabilities)})


type Answer = NoulAnswer | ScoreAnswer | ChoiceAnswer

_ANSWER_TYPES = (("noul", NoulAnswer), ("score", ScoreAnswer), ("choice", ChoiceAnswer))


def answer_from_sdk(answer: object) -> Answer | None:
    kind = getattr(answer, "type", None)
    for tag, answer_type in _ANSWER_TYPES:
        if kind == tag:
            return answer_type.from_sdk(answer)
    return None


@dataclass(frozen=True, slots=True)
class Fitted:
    """Answers checked against their questions. Only `Answered.fit` makes one.

    A raw reply has no accessors, so reading an unchecked answer is a type error.
    """

    answers: Mapping[str, Answer]

    def yes(self, key: str) -> float:
        answer = self.answers[key]
        if not isinstance(answer, NoulAnswer):
            raise TypeError(key)
        return answer.p_yes

    def score(self, key: str) -> ScoreAnswer:
        answer = self.answers[key]
        if not isinstance(answer, ScoreAnswer):
            raise TypeError(key)
        return answer

    def choice(self, key: str) -> ChoiceAnswer:
        answer = self.answers[key]
        if not isinstance(answer, ChoiceAnswer):
            raise TypeError(key)
        return answer


@dataclass(frozen=True, slots=True)
class Answered:
    answers: Mapping[str, Answer]

    def fit(self, questions: Mapping[str, Question]) -> Fitted | None:
        """The answers to these questions, or None unless each has one of its own kind."""
        if not all(
            _answers(question, self.answers.get(key)) for key, question in questions.items()
        ):
            return None
        return Fitted({key: self.answers[key] for key in questions})

    def to_json(self) -> str:
        return _canonical_json(
            {key: answer.to_json_value() for key, answer in self.answers.items()}
        )

    @staticmethod
    def from_json(text: str) -> Answered | None:
        try:
            raw = json.loads(text)
        except json.JSONDecodeError:
            return None
        if not isinstance(raw, dict) or not raw:
            return None
        answers: dict[str, Answer] = {}
        for key, value in raw.items():
            if not isinstance(key, str):
                return None
            parsed = _answer_from_json(value)
            if parsed is None:
                return None
            answers[key] = parsed
        return Answered(answers)


def _answers(question: Question, answer: object) -> bool:
    if isinstance(question, Noul):
        return isinstance(answer, NoulAnswer)
    if isinstance(question, Score):
        return isinstance(answer, ScoreAnswer)
    return isinstance(answer, ChoiceAnswer)


def _answer_from_json(value: object) -> Answer | None:
    if not isinstance(value, dict):
        return None
    for _, answer_type in _ANSWER_TYPES:
        answer = answer_type.from_json_value(value)
        if answer is not None:
            return answer
    return None


def _number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _unit(value: object) -> TypeGuard[int | float]:
    return _number(value) and 0 <= float(value) <= 1


class Unavailable(Enum):
    NO_SDK = "the TypeSafe SDK is not installed; install skillint[jev]"
    NO_KEY = "TYPESAFE_API_KEY is not set"
    AUTH = "TypeSafe rejected the API key"
    RATE_LIMITED = "TypeSafe kept answering 429 after retries"
    NETWORK = "TypeSafe could not be reached"
    REJECTED = "TypeSafe rejected the request"
    WRONG_MODEL = f"TypeSafe answered with a model other than {MODEL}"
    TOO_LARGE = f"the request would exceed about {REQUEST_TOKEN_BUDGET} tokens"

    @property
    def note(self) -> str:
        return self.value

    @property
    def stops_the_run(self) -> bool:
        return self not in {Unavailable.REJECTED, Unavailable.TOO_LARGE}


type Reply = Answered | Unavailable


class AskKey(str):
    pass


class Part(Enum):
    DESCRIPTION = "description checks"
    BODY = "body checks"
    RANK = "overlap rank"
    VERIFY = "overlap verify"


@dataclass(frozen=True, slots=True)
class Ask:
    subject: str
    state: Mapping[str, Json]
    questions: Mapping[str, Question]
    part: Part | None = None

    def payload(self) -> dict[str, Json]:
        return {
            "model": MODEL,
            "state": self.state,
            "questions": {key: wire(question) for key, question in self.questions.items()},
        }

    @property
    def key(self) -> AskKey:
        return AskKey(hashlib.sha256(_canonical_json(self.payload()).encode()).hexdigest())


class Oracle(Protocol):
    def answer(self, asks: Sequence[Ask]) -> Mapping[AskKey, Reply]: ...


@dataclass(frozen=True, slots=True)
class Text:
    value: str
    line: int
    column: int


@dataclass(frozen=True, slots=True)
class Subject:
    skill: str
    name: str | None
    description: Text
    body: Text | None


def _fits(ask: Ask) -> bool:
    return len(_canonical_json(ask.payload())) // 4 <= REQUEST_TOKEN_BUDGET
