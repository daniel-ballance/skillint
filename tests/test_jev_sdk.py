import json
from pathlib import Path

import pytest

from skillint._jev import AnswerCache, JevOracle
from skillint._judge import MODEL, Answered, Ask, Noul, NoulAnswer, Unavailable
from skillint.cli import run

sdk = pytest.importorskip("typesafe_sdk")
httpx2 = pytest.importorskip("httpx2")

SENTINEL_KEY = "ts-test-sentinel-0000"
ROOT = Path(__file__).parent
SKILL = ROOT / "validate-fixtures" / "description-when" / "description-when"


def _ask(
    description: str,
    instructions: str = "Besides saying what the skill does, does `description` say when?",
) -> Ask:
    return Ask("skill", {"description": description}, {"desc_when": Noul(instructions)})


def _client(handler):
    return sdk.TypeSafeClient(
        api_key=SENTINEL_KEY,
        model=MODEL,
        transport=httpx2.MockTransport(handler),
        compression=False,
        retry=sdk.RetryPolicy(max_retries=0),
    )


def _json_response(status: int, payload: dict[str, object]):
    return httpx2.Response(status, json=payload)


def test_description_asks_send_only_the_description_to_the_pinned_model() -> None:
    seen: list[dict[str, object]] = []

    def handler(request):
        seen.append(json.loads(request.content))
        return _json_response(
            200,
            {
                "model": MODEL,
                "answers": {"desc_when": {"type": "noul", "noul": 0.2}},
                "usage": {"input_tokens": 10, "output_tokens": 1},
            },
        )

    from skillint._jev import _send

    reply = _send(_client(handler), _ask("Formats SQL. Use when the user pastes SQL."))
    assert reply == Answered({"desc_when": NoulAnswer(0.2)})
    assert seen[0]["model"] == MODEL
    state = seen[0]["state"]
    assert isinstance(state, dict)
    assert state == {"description": "Formats SQL. Use when the user pastes SQL."}
    assert "body" not in state


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (401, Unavailable.AUTH),
        (403, Unavailable.AUTH),
        (429, Unavailable.RATE_LIMITED),
        (503, Unavailable.NETWORK),
        (422, Unavailable.REJECTED),
    ],
)
def test_http_failures_map_to_reasons(status: int, reason: Unavailable) -> None:
    from skillint._jev import _send

    def handler(request):
        return _json_response(status, {"error": SENTINEL_KEY})

    reply = _send(_client(handler), _ask("Formats SQL."))
    assert reply is reason
    assert SENTINEL_KEY not in reason.value


def test_another_model_is_wrong_model() -> None:
    from skillint._jev import _send

    def handler(request):
        return _json_response(
            200,
            {
                "model": "jev-1.15.0",
                "answers": {"desc_when": {"type": "noul", "noul": 0.2}},
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )

    assert _send(_client(handler), _ask("Formats SQL.")) is Unavailable.WRONG_MODEL


def test_the_key_never_reaches_output_or_cache(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skillint._jev import _send

    monkeypatch.setenv("TYPESAFE_API_KEY", SENTINEL_KEY)

    def handler(request):
        return _json_response(401, {"error": SENTINEL_KEY, "message": SENTINEL_KEY})

    client = _client(handler)
    oracle = JevOracle(AnswerCache(tmp_path), connect=lambda: lambda ask: _send(client, ask))
    code = run(["validate", "--judge", "jev", str(SKILL)], oracle=oracle)
    captured = capsys.readouterr()
    assert code == 0
    assert SENTINEL_KEY not in captured.out
    assert SENTINEL_KEY not in captured.err
    assert "INFO judge.skipped" in captured.out
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert SENTINEL_KEY not in path.read_text(errors="replace")
