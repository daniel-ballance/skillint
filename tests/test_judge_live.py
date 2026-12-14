import importlib.util
import os
from pathlib import Path

import pytest

from skillint import judge, load_skill, validate_skill

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TYPESAFE_API_KEY", "").strip(),
        reason="TYPESAFE_API_KEY is not set",
    ),
    pytest.mark.skipif(
        importlib.util.find_spec("typesafe_sdk") is None,
        reason="typesafe-sdk is not installed",
    ),
]


def test_live_jev_answers_without_a_skip_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SKILLINT_CACHE_DIR", str(tmp_path / "cache"))
    skill_dir = tmp_path / "pdf-tools"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        "---\n"
        "name: pdf-tools\n"
        "description: Extracts text from PDF files. Use when the user asks for PDF text.\n"
        "---\n"
        "# Extract\n"
        "\n"
        "Use pdfplumber.\n"
    )
    try:
        report = judge([load_skill(skill_dir)], into=validate_skill(load_skill(skill_dir)))
    except Exception as error:
        raise AssertionError(type(error).__name__) from None
    assert not any(item.rule_id == "judge.skipped" for item in report.diagnostics)
    assert list((tmp_path / "cache").rglob("*.json"))
