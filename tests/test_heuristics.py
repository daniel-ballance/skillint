"""Cases taken from real skills where a rule used to misfire."""

import json
from pathlib import Path

import pytest

from skillint import lint_skill, load_skill, reference_graph, validate_skill

_OK = "Use when checking a rule against a small sample skill in a test."


def _skill(root: Path, description: str = _OK, body: str = "Body text.\n", **files: str) -> Path:
    skill = root / "demo"
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: demo\ndescription: {json.dumps(description)}\n---\n# Demo\n\n{body}"
    )
    for name, text in files.items():
        path = skill / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return skill


def _found(report, rule_id: str) -> list[str]:
    return [item.message for item in report.diagnostics if item.rule_id == rule_id]


@pytest.mark.parametrize(
    "description",
    [
        "Use this skill to draft release notes from merged pull requests.",
        "Use the skill for long documents that need a table of contents.",
        "Drafts release notes. Use it to summarize merged changes.",
        "Formats SQL queries. Triggers on: format this query, tidy the SQL.",
        "Formats SQL queries. Triggered by requests to tidy a query.",
    ],
)
def test_common_trigger_phrasings_count(tmp_path, description) -> None:
    report = validate_skill(load_skill(_skill(tmp_path, description)))
    assert _found(report, "validate.description-when") == []


def test_a_description_with_no_trigger_is_still_reported(tmp_path) -> None:
    text = "Toolkit for testing local web applications and capturing browser screenshots."
    report = validate_skill(load_skill(_skill(tmp_path, text)))
    assert _found(report, "validate.description-when") == ["description has no trigger clause"]


@pytest.mark.parametrize(
    "description",
    [
        "Use when handling I/O errors in a file sync between two machines.",
        "Use when planning Phase I of a migration between two database systems.",
        "Use when a Type I error rate needs checking in a statistics report.",
    ],
)
def test_io_and_roman_numerals_are_not_first_person(tmp_path, description) -> None:
    report = validate_skill(load_skill(_skill(tmp_path, description)))
    assert _found(report, "validate.description-person") == []


@pytest.mark.parametrize("description", ["Use when I need notes.", "Use when you and/or I ask."])
def test_first_person_is_still_reported(tmp_path, description) -> None:
    report = validate_skill(load_skill(_skill(tmp_path, description)))
    assert len(_found(report, "validate.description-person")) == 1


def test_a_quantity_is_not_a_dated_conditional(tmp_path) -> None:
    body = (
        "Increase the limit by 2000 tokens.\nTrim after 1900 characters.\n"
        "Scale by 2000x or by 2000%.\nThe old API works until 2027.\nRemoved by March 2026.\n"
    )
    report = validate_skill(load_skill(_skill(tmp_path, body=body)))
    assert _found(report, "validate.time-sensitive") == [
        "dated conditional 'until 2027'",
        "dated conditional 'by March 2026'",
    ]


def _dependencies(tmp_path, body: str, **files: str) -> list[str]:
    body += "\nRun `python scripts/fetch.py` to start.\n"
    report = validate_skill(load_skill(_skill(tmp_path, body=body, **files)))
    return _found(report, "validate.script-dependencies")


def test_an_everyday_word_does_not_document_a_package(tmp_path) -> None:
    files = {"scripts/fetch.py": "import requests\nimport httpx\n"}
    assert _dependencies(tmp_path, "Handle user requests quickly with httpx.\n", **files) == [
        "imports 'requests', which is not documented"
    ]


@pytest.mark.parametrize(
    "body",
    [
        "Fetch pages with `requests`.\n",
        "Install requests first.\n",
        "Uses requests and httpx.\n",
        "```sh\npip install requests\n```\n",
    ],
)
def test_an_everyday_word_documents_a_package_in_code_or_beside_a_cue(tmp_path, body) -> None:
    assert _dependencies(tmp_path, body, **{"scripts/fetch.py": "import requests\n"}) == []


def test_one_finding_per_undocumented_package(tmp_path) -> None:
    files = {
        "scripts/fetch.py": "import lxml\nimport lxml.etree\nimport tools\nimport more\n",
        "scripts/tools.py": "import lxml\n",
        "scripts/more.py": "from lxml import etree\nimport defusedxml\n",
    }
    assert _dependencies(tmp_path, "", **files) == [
        "imports 'lxml', which is not documented; 2 more files import it",
        "imports 'defusedxml', which is not documented",
    ]


def _evals(tmp_path, data: object) -> list[str]:
    skill = _skill(tmp_path, **{"evals/evals.json": json.dumps(data)})
    return _found(validate_skill(load_skill(skill)), "validate.evals")


def _case(**extra: object) -> dict[str, object]:
    return {"id": 1, "prompt": "Do it", "expected_output": "Done", **extra}


def test_evals_accept_expectations_from_skill_creator(tmp_path) -> None:
    cases = [_case(files=[], expectations=["The output names the file"]) for _ in range(3)]
    assert _evals(tmp_path, {"skill_name": "demo", "evals": cases}) == []


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        ([], "the top level must be an object"),
        ({"skill_name": "demo"}, "missing key 'evals'"),
        ({"skill_name": "demo", "evals": [], "notes": 1}, "unknown key 'notes'"),
        (
            {"skill_name": "demo", "evals": [_case(), _case(grader="x")]},
            "case 2: unknown key 'grader'",
        ),
        (
            {"skill_name": "demo", "evals": [{"id": 1, "prompt": "x"}]},
            "case 1: missing key 'expected_output'",
        ),
        (
            {"skill_name": "demo", "evals": [_case(files="a.txt")]},
            "case 1: files must be a list of strings",
        ),
        (
            {"skill_name": "demo", "evals": [_case(id=1.5)]},
            "case 1: id must be a string or an integer",
        ),
    ],
)
def test_evals_schema_message_names_the_problem(tmp_path, data, problem) -> None:
    assert _evals(tmp_path, data) == [f"evals/evals.json does not match the eval schema: {problem}"]


def test_yaml_error_says_why_and_how_to_fix_a_colon(tmp_path) -> None:
    skill = tmp_path / "demo"
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Formats SQL. Triggers on: tidy this query.\n---\n# Demo\n"
    )
    (message,) = _found(lint_skill(load_skill(skill)), "skill.frontmatter")
    assert message == (
        "frontmatter YAML is invalid: mapping values are not allowed here. "
        'Quote a value that contains ": "'
    )


def _hops(skill: Path) -> dict[str, int]:
    return {str(path): hop for path, hop in reference_graph(load_skill(skill)).hops.items()}


def test_directory_named_with_a_dot_prefix_is_reached(tmp_path) -> None:
    body = "Search the `./canvas-fonts` directory. The word assets alone names nothing.\n"
    files = {
        "canvas-fonts/a.ttf": "x",
        "assets/logo.txt": "x",
        "references/guide.md": "See ../data\n",
    }
    skill = _skill(
        tmp_path, body=body + "Read references/guide.md.\n", **files, **{"data/x.csv": "1"}
    )
    assert _hops(skill) == {
        "SKILL.md": 0,
        "canvas-fonts/a.ttf": 1,
        "references/guide.md": 1,
        "data/x.csv": 2,
    }


def test_python_imports_reach_packages_and_relative_modules(tmp_path) -> None:
    files = {
        "scripts/__init__.py": "",
        "scripts/office/validate.py": (
            "from helpers import rezip\nfrom validators import DocxValidator\n"
            "import validators.redlining\nfrom scripts.shared import util\nimport absent.thing\n"
        ),
        "scripts/office/helpers/__init__.py": "from .zip import rezip\n",
        "scripts/office/helpers/zip.py": "from ..common import names\n",
        "scripts/office/common.py": "",
        "scripts/office/validators/__init__.py": "from .docx import DocxValidator\n",
        "scripts/office/validators/docx.py": "from . import base\n",
        "scripts/office/validators/base.py": "",
        "scripts/office/validators/redlining.py": "",
        "scripts/office/validators/unused.py": "",
        "scripts/shared/util.py": "",
        "scripts/absent.py": "",
    }
    skill = _skill(tmp_path, body="Run `python scripts/office/validate.py`.\n", **files)
    hops = _hops(skill)
    assert hops == {
        "SKILL.md": 0,
        "scripts/office/validate.py": 1,
        "scripts/__init__.py": 2,
        "scripts/office/helpers/__init__.py": 2,
        "scripts/office/validators/__init__.py": 2,
        "scripts/office/validators/redlining.py": 2,
        "scripts/shared/util.py": 2,
        "scripts/office/helpers/zip.py": 3,
        "scripts/office/validators/docx.py": 3,
        "scripts/office/common.py": 4,
        "scripts/office/validators/base.py": 4,
    }
    unreachable = _found(lint_skill(load_skill(skill)), "skill.unreachable")
    assert len(unreachable) == 2  # validators/unused.py and scripts/absent.py


def test_long_data_files_are_exempt_from_the_line_limit(tmp_path) -> None:
    long = "line\n" * 501
    files = {f"references/big{suffix}": long for suffix in (".xsd", ".json", ".html", ".md", ".py")}
    body = "Read references/.\n"
    report = lint_skill(load_skill(_skill(tmp_path, body=body, **files)))
    assert sorted(
        item.path for item in report.diagnostics if item.rule_id == "skill.text-lines"
    ) == [
        "references/big.md",
        "references/big.py",
    ]


def test_python_example_in_markdown_reaches_the_modules_it_imports(tmp_path) -> None:
    body = (
        "Build a GIF:\n\n"
        "- Example:\n\n"
        "  ```python\n"
        "  from core.gif_builder import GIFBuilder\n"
        "  from core import easing\n"
        "  ```\n\n"
        "```text\nimport core.unused\n```\n"
    )
    files = {"core/gif_builder.py": "from .frames import compose\n", "core/frames.py": ""}
    files |= {"core/easing.py": "", "core/unused.py": ""}
    assert _hops(_skill(tmp_path, body=body, **files)) == {
        "SKILL.md": 0,
        "core/gif_builder.py": 1,
        "core/easing.py": 1,
        "core/frames.py": 2,
    }


def test_import_chains_do_not_count_as_reading_depth(tmp_path) -> None:
    files = {f"scripts/m{n}.py": f"import m{n + 1}\n" for n in range(1, 6)}
    files["scripts/m6.py"] = ""
    skill = _skill(tmp_path, body="Run `python scripts/m1.py`.\n", **files)
    assert _hops(skill)["scripts/m6.py"] == 6
    assert _found(lint_skill(load_skill(skill)), "skill.hop-depth") == []
