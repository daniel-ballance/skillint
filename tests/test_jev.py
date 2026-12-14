import os
import subprocess
import sys
from pathlib import Path

import pytest

from skillint import Report, judge, load_skill
from skillint._jev import AnswerCache, JevOracle, default_cache_dir
from skillint._judge import (
    MODEL,
    Answered,
    Ask,
    Choice,
    ChoiceAnswer,
    Noul,
    NoulAnswer,
    Reply,
    Unavailable,
)

SENTINEL_KEY = "ts-test-sentinel-0000"
ROOT = Path(__file__).parent
SKILL = ROOT / "validate-fixtures" / "description-when" / "description-when"


def _ask(
    description: str,
    instructions: str = "Besides saying what the skill does, does `description` say when?",
) -> Ask:
    return Ask("skill", {"description": description}, {"desc_when": Noul(instructions)})


def test_a_rerun_sends_nothing(tmp_path: Path) -> None:
    sent: list[Ask] = []

    def send(ask: Ask) -> Answered:
        sent.append(ask)
        return Answered({"desc_when": NoulAnswer(0.1)})

    asks = [_ask("Formats SQL. Use when the user pastes SQL.")]
    oracle = JevOracle(AnswerCache(tmp_path), connect=lambda: send)
    first = oracle.answer(asks)
    second = JevOracle(
        AnswerCache(tmp_path), connect=lambda: pytest.fail("connected on a warm cache")
    ).answer(asks)
    assert first == second
    assert len(sent) == 1


def test_identical_asks_are_sent_once(tmp_path: Path) -> None:
    sent: list[Ask] = []

    def send(ask: Ask) -> Answered:
        sent.append(ask)
        return Answered({"desc_when": NoulAnswer(0.1)})

    ask = _ask("Formats SQL. Use when the user pastes SQL.")
    JevOracle(AnswerCache(tmp_path), connect=lambda: send).answer([ask, ask])
    assert len(sent) == 1


def test_unavailable_is_never_cached(tmp_path: Path) -> None:
    sent: list[Ask] = []

    def send(ask: Ask) -> Answered:
        sent.append(ask)
        return Answered({"desc_when": NoulAnswer(0.1)})

    asks = [_ask("Formats SQL. Use when the user pastes SQL.")]
    missed = JevOracle(AnswerCache(tmp_path), connect=lambda: Unavailable.NO_KEY).answer(asks)
    assert missed[asks[0].key] is Unavailable.NO_KEY
    hit = JevOracle(AnswerCache(tmp_path), connect=lambda: send).answer(asks)
    assert hit[asks[0].key] == Answered({"desc_when": NoulAnswer(0.1)})
    assert len(sent) == 1


def test_a_torn_entry_is_a_miss_and_is_rewritten(tmp_path: Path) -> None:
    ask = _ask("Formats SQL. Use when the user pastes SQL.")
    path = tmp_path / ask.key[:2] / f"{ask.key}.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json")
    sent: list[Ask] = []

    def send(item: Ask) -> Answered:
        sent.append(item)
        return Answered({"desc_when": NoulAnswer(0.2)})

    reply = JevOracle(AnswerCache(tmp_path), connect=lambda: send).answer([ask])
    assert reply[ask.key] == Answered({"desc_when": NoulAnswer(0.2)})
    assert len(sent) == 1
    assert Answered.from_json(path.read_text()) == Answered({"desc_when": NoulAnswer(0.2)})


def test_a_corrupt_cache_entry_is_a_miss_and_is_rewritten(tmp_path: Path) -> None:
    ask = _ask("Formats SQL. Use when the user pastes SQL.")
    path = tmp_path / ask.key[:2] / f"{ask.key}.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xfe not utf-8")
    sent: list[Ask] = []

    def send(item: Ask) -> Answered:
        sent.append(item)
        return Answered({"desc_when": NoulAnswer(0.2)})

    reply = JevOracle(AnswerCache(tmp_path), connect=lambda: send).answer([ask])
    assert reply[ask.key] == Answered({"desc_when": NoulAnswer(0.2)})
    assert len(sent) == 1
    assert Answered.from_json(path.read_text()) == Answered({"desc_when": NoulAnswer(0.2)})


def test_a_rate_limit_stops_further_sends(tmp_path: Path) -> None:
    sent: list[str] = []

    def send(ask: Ask) -> Unavailable:
        sent.append(str(ask.state["description"]))
        return Unavailable.RATE_LIMITED

    asks = [_ask("one"), _ask("two")]
    replies = JevOracle(AnswerCache(tmp_path), connect=lambda: send, workers=1).answer(asks)
    assert sent == ["one"]
    assert set(replies.values()) == {Unavailable.RATE_LIMITED}


def _is_verify(ask: Ask) -> bool:
    skill = ask.state.get("skill")
    return isinstance(skill, dict) and "excerpt" in skill


def test_a_rate_limit_stops_sends_in_a_later_round(tmp_path: Path) -> None:
    skills = [
        load_skill(ROOT / "judge-fixtures" / "overlap-pair" / name) for name in ("alpha", "beta")
    ]
    cache = AnswerCache(tmp_path)

    def warm(ask: Ask) -> Reply:
        question = next(iter(ask.questions.values()))
        if not isinstance(question, Choice):
            return Unavailable.REJECTED
        key = next(iter(ask.questions))
        probabilities = {name: 0.9 for name in question.options if name != "none_of_these"}
        probabilities["none_of_these"] = 0.05
        return Answered({key: ChoiceAnswer(probabilities)})

    judge(skills, into=Report(()), oracle=JevOracle(cache, connect=lambda: warm, workers=1))
    sent: list[Ask] = []

    def limited(ask: Ask) -> Unavailable:
        sent.append(ask)
        return Unavailable.RATE_LIMITED

    judge(skills, into=Report(()), oracle=JevOracle(cache, connect=lambda: limited, workers=1))
    assert sent
    assert [ask for ask in sent if _is_verify(ask)] == []


def test_an_edited_question_misses_the_cache(tmp_path: Path) -> None:
    sent: list[Ask] = []

    def send(ask: Ask) -> Answered:
        sent.append(ask)
        return Answered({"desc_when": NoulAnswer(0.1)})

    oracle = JevOracle(AnswerCache(tmp_path), connect=lambda: send)
    oracle.answer([_ask("Formats SQL.", "Does `description` say when?")])
    oracle.answer([_ask("Formats SQL.", "Does `description` name a trigger?")])
    assert len(sent) == 2


def test_a_changed_description_misses_the_cache(tmp_path: Path) -> None:
    sent: list[str] = []

    def send(ask: Ask) -> Answered:
        sent.append(str(ask.state["description"]))
        return Answered({"desc_when": NoulAnswer(0.1)})

    oracle = JevOracle(AnswerCache(tmp_path), connect=lambda: send)
    oracle.answer([_ask("Formats SQL.")])
    oracle.answer([_ask("Formats SQL files.")])
    assert sent == ["Formats SQL.", "Formats SQL files."]


def test_a_send_error_does_not_leak_its_text(tmp_path: Path) -> None:
    def send(ask: Ask) -> Answered:
        raise RuntimeError(SENTINEL_KEY)

    replies = JevOracle(AnswerCache(tmp_path), connect=lambda: send).answer([_ask("Formats SQL.")])
    assert list(replies.values()) == [Unavailable.NETWORK]
    assert SENTINEL_KEY not in Unavailable.NETWORK.value
    assert list(tmp_path.rglob("*.json")) == []


def test_cache_dir_uses_the_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SKILLINT_CACHE_DIR", str(tmp_path))
    assert default_cache_dir() == tmp_path / "skillint" / "judge" / MODEL


def test_a_miss_without_a_key_does_not_import_the_sdk(tmp_path: Path) -> None:
    script = """
import os
import sys
from pathlib import Path

os.environ.pop("TYPESAFE_API_KEY", None)
from skillint._jev import jev_oracle
from skillint._judge import Ask, Noul, Unavailable

ask = Ask("skill", {"description": "Formats SQL."}, {"desc_when": Noul("when?")})
replies = jev_oracle(cache_dir=Path(sys.argv[1])).answer([ask])
assert "typesafe_sdk" not in sys.modules
assert list(replies.values()) == [Unavailable.NO_KEY]
"""
    env = os.environ.copy()
    env.pop("TYPESAFE_API_KEY", None)
    completed = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path)],
        cwd=ROOT.parent,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
