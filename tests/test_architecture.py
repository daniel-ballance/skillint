from __future__ import annotations

import ast
import inspect
import re
import shutil
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import fields as dataclass_fields
from dataclasses import is_dataclass
from pathlib import Path

from skillint import (
    BuildResult,
    Report,
    Target,
    build_collection,
    build_skill,
    judge,
    lint_skill,
    load_skill,
    reference_graph,
    validate_collection,
    validate_skill,
    write_build,
)
from skillint._judge import (
    JUDGE_CHECKS,
    Answer,
    Answered,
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
    judge_rule_ids,
)
from skillint._rules import COLLECTION_RULES, RULES, VALIDATE_RULES, FieldRule, MarkdownRule

TESTS_DIR = Path(__file__).parent
PKG_DIR = TESTS_DIR.parent
REPO_ROOT = PKG_DIR
SRC_DIR = PKG_DIR / "src" / "skillint"

_IO_MODULES = frozenset(
    {"_parse.py", "_markdown.py", "_jev.py", "_build.py", "_config.py", "cli.py"}
)
_FORBIDDEN_PURE_IMPORTS = frozenset(
    {"os", "io", "shutil", "tempfile", "subprocess", "socket", "http", "urllib.request"}
)
_BUILD_IO_FUNCTIONS = frozenset({"write_build", "_publish"})


def _parse_module(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _imported_targets(tree: ast.AST) -> list[tuple[str, bool]]:
    """Return (module_or_symbol, is_top_level) pairs across an AST."""
    found: list[tuple[str, bool]] = []

    def visit(node: ast.AST, *, in_function: bool) -> None:
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((alias.name, not in_function))
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            found.append((module, not in_function))
            for alias in node.names:
                if module:
                    found.append((f"{module}.{alias.name}", not in_function))
        next_in_function = in_function or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        for child in ast.iter_child_nodes(node):
            visit(child, in_function=next_in_function)

    visit(tree, in_function=False)
    return found


def _matches_prefix(name: str, prefix: str) -> bool:
    return name == prefix or name.startswith(f"{prefix}.")


def test_third_party_import_boundaries() -> None:
    single_module_owners = {
        "ruamel": "_parse.py",
        "pymarkdown": "_markdown.py",
        "typesafe_sdk": "_jev.py",
        "markdown_it": "_links.py",
    }
    lazy_only_imports = {
        "pymarkdown": "_markdown.py",
        "typesafe_sdk": "_jev.py",
        "skillint._jev": "_judge.py",
    }
    for path in sorted(SRC_DIR.glob("*.py")):
        imports = _imported_targets(_parse_module(path))
        for prefix, owner in single_module_owners.items():
            if path.name != owner:
                bad = [name for name, _ in imports if _matches_prefix(name, prefix)]
                assert bad == [], f"{path.name} must not import {prefix} (owned by {owner}): {bad}"
        for prefix, owner in lazy_only_imports.items():
            for name, top_level in imports:
                if not _matches_prefix(name, prefix):
                    continue
                assert path.name == owner, (
                    f"{path.name} must not import {prefix} (owned by {owner})"
                )
                assert not top_level, (
                    f"{path.name} must import {prefix} lazily inside a function, not at module level"
                )
        if path.name == "__init__.py":
            cli_imports = [
                name
                for name, _ in imports
                if _matches_prefix(name, "skillint.cli") or name == "cli"
            ]
            assert cli_imports == [], "__init__.py must not import cli"


def test_pure_modules_have_no_filesystem_or_process_io() -> None:
    for path in sorted(SRC_DIR.glob("*.py")):
        if path.name in _IO_MODULES:
            continue
        tree = _parse_module(path)
        imports = _imported_targets(tree)
        forbidden = [
            name
            for name, _ in imports
            if any(_matches_prefix(name, bad) for bad in _FORBIDDEN_PURE_IMPORTS)
            or name == "pathlib.Path"
        ]
        assert forbidden == [], (
            f"{path.name} must stay pure (load_skill is the single disk-read boundary): "
            f"forbidden imports {forbidden}"
        )
        open_calls = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "open"
        ]
        assert open_calls == [], (
            f"{path.name} must stay pure and not call open() (lines {open_calls})"
        )


def test_build_projection_functions_stay_pure() -> None:
    tree = _parse_module(SRC_DIR / "_build.py")
    io_names = {"Path", "TemporaryDirectory", "open"}
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name in _BUILD_IO_FUNCTIONS:
            continue
        used = {
            child.id
            for child in ast.walk(node)
            if isinstance(child, ast.Name) and child.id in io_names
        }
        assert used == set(), (
            f"_build.{node.name} must stay pure over loaded Skill data; found I/O names {sorted(used)}"
        )


def test_all_analysis_rules_and_build_work_after_source_dir_deleted(tmp_path: Path) -> None:
    source = tmp_path / "demo"
    shutil.copytree(TESTS_DIR / "build-fixtures" / "collection" / "demo", source)
    skill = load_skill(source)

    expected_graph = reference_graph(skill)
    expected_lint = lint_skill(skill)
    expected_validate = validate_skill(skill)
    expected_collection = validate_collection([skill])
    expected_build_one = build_skill(skill, Target.PI)
    expected_build_all = build_collection([skill], tuple(Target))

    def stub_answer(question: Question) -> Answer:
        if isinstance(question, Noul):
            return NoulAnswer(0.5)
        if isinstance(question, Score):
            return ScoreAnswer(0.0, len(question.levels), 0.0)
        if isinstance(question, Choice):
            return ChoiceAnswer({})
        raise TypeError(type(question))

    class StubOracle:
        def answer(self, asks: Sequence[Ask]) -> Mapping[AskKey, Reply]:
            return {
                ask.key: Answered(
                    {key: stub_answer(question) for key, question in ask.questions.items()}
                )
                for ask in asks
            }

    expected_judge = judge([skill], into=expected_validate, oracle=StubOracle())

    shutil.rmtree(source)
    assert not source.exists()

    assert reference_graph(skill) == expected_graph
    assert lint_skill(skill) == expected_lint
    assert validate_skill(skill) == expected_validate
    assert validate_collection([skill]) == expected_collection
    assert build_skill(skill, Target.PI) == expected_build_one
    assert build_collection([skill], tuple(Target)) == expected_build_all
    assert judge([skill], into=expected_validate, oracle=StubOracle()) == expected_judge


def test_ruamel_types_never_leak_from_load_skill() -> None:
    sample_dirs = [
        TESTS_DIR / "build-fixtures" / "collection" / "demo",
        TESTS_DIR / "fixtures" / "metadata-number" / "metadata-number",
        TESTS_DIR / "fixtures" / "allowed-tools-list" / "allowed-tools-list",
    ]
    seen: set[int] = set()

    def walk(obj: object) -> None:
        if id(obj) in seen or obj is None or isinstance(obj, (str, bytes, int, float, bool)):
            return
        seen.add(id(obj))
        module = type(obj).__module__
        assert not module.startswith("ruamel"), f"ruamel type leaked out of load_skill: {type(obj)}"
        if is_dataclass(obj) and not isinstance(obj, type):
            for field in dataclass_fields(obj):
                walk(getattr(obj, field.name))
        elif isinstance(obj, Mapping):
            for key, value in obj.items():
                walk(key)
                walk(value)
        elif isinstance(obj, (tuple, list, set, frozenset)):
            for item in obj:
                walk(item)

    for skill_dir in sample_dirs:
        walk(load_skill(skill_dir))


def test_rule_table_invariants() -> None:
    all_ids = [
        *(rule.id for rule in RULES),
        *(rule.id for rule in VALIDATE_RULES),
        *(rule.id for rule in COLLECTION_RULES),
        *judge_rule_ids(),
    ]
    assert len(all_ids) == len(set(all_ids)), "Rule IDs across rule tables must be unique"

    for rule in RULES:
        if isinstance(rule, MarkdownRule):
            assert rule.id.startswith("markdown."), rule.id
        else:
            assert rule.id.startswith("skill."), rule.id
    for rule in (*VALIDATE_RULES, *COLLECTION_RULES):
        assert rule.id.startswith("validate."), rule.id
    for rule_id in judge_rule_ids():
        assert rule_id.startswith("judge."), rule_id

    field_keys = [rule.key for rule in RULES if isinstance(rule, FieldRule)]
    assert len(field_keys) == len(set(field_keys)), "FieldRule frontmatter keys must be unique"
    assert len(JUDGE_CHECKS) + 1 == len(judge_rule_ids())


def test_check_script_matches_ci_workflow() -> None:
    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    check_text = (REPO_ROOT / "scripts" / "check").read_text(encoding="utf-8")
    ci_commands = re.findall(r"^\s*run:\s*(uv\s+.+)$", ci_text, flags=re.MULTILINE)
    script_commands = [
        f"uv {match}" for match in re.findall(r"^\s*run_uv\s+(.+)$", check_text, flags=re.MULTILINE)
    ]
    assert script_commands == ci_commands, (
        f"scripts/check drifted from .github/workflows/ci.yml:\n"
        f"  scripts/check: {script_commands}\n"
        f"  ci.yml:        {ci_commands}"
    )


def test_release_workflow_and_hooks_match_the_project() -> None:
    from ruamel.yaml import YAML

    from skillint.cli import _COMMAND_USAGE

    workflows = REPO_ROOT / ".github" / "workflows"
    pins = [
        sorted(set(re.findall(r"uses:\s*(\S+)", (workflows / name).read_text(encoding="utf-8"))))
        for name in ("ci.yml", "release.yml", "corpus.yml")
    ]
    assert pins[0] == pins[1] == pins[2]

    pyproject = tomllib.loads((PKG_DIR / "pyproject.toml").read_text(encoding="utf-8"))
    hooks = YAML(typ="safe").load(
        (REPO_ROOT / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
    )
    assert [hook["id"] for hook in hooks] == ["skillint-lint", "skillint-validate"]
    for hook in hooks:
        program, command = hook["entry"].split()
        assert program in pyproject["project"]["scripts"] and command in _COMMAND_USAGE
        assert hook["language"] == "python" and hook["pass_filenames"] is False

    version = pyproject["project"]["version"]
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## {version}\n" in changelog and "## Unreleased\n" in changelog


def test_project_skills_pass_their_own_checks() -> None:
    from skillint import Target

    skills = sorted(path for path in (REPO_ROOT / ".agents" / "skills").iterdir() if path.is_dir())
    assert skills
    for path in skills:
        skill = load_skill(path)
        found = (
            *lint_skill(skill, targets=list(Target)).diagnostics,
            *validate_skill(skill).diagnostics,
        )
        assert [f"{item.rule_id} {item.message}" for item in found] == []
        mirror = REPO_ROOT / ".claude" / "skills" / path.name
        assert mirror.is_dir() and not mirror.is_symlink()
        expected_files = {
            item.relative_to(path).as_posix(): item.read_bytes()
            for item in sorted(path.rglob("*"))
            if item.is_file()
        }
        actual_files = {
            item.relative_to(mirror).as_posix(): item.read_bytes()
            for item in sorted(mirror.rglob("*"))
            if item.is_file()
        }
        assert actual_files == expected_files


def test_ruff_banned_api_covers_third_party_boundaries() -> None:
    pyproject = tomllib.loads((PKG_DIR / "pyproject.toml").read_text(encoding="utf-8"))
    lint_cfg = pyproject["tool"]["ruff"]["lint"]
    assert "TID251" in lint_cfg["select"]
    banned = lint_cfg["flake8-tidy-imports"]["banned-api"]
    for pkg in ("ruamel", "pymarkdown", "typesafe_sdk", "markdown_it"):
        assert pkg in banned


def test_internal_layer_boundaries() -> None:
    low_level = ("_model.py", "_lines.py", "_links.py", "_python.py")
    high_level_prefixes = (
        "skillint._rules",
        "skillint._validate",
        "skillint._build",
        "skillint._judge",
        "skillint._jev",
        "skillint.cli",
    )
    for filename in low_level:
        imports = _imported_targets(_parse_module(SRC_DIR / filename))
        bad = [
            name
            for name, _ in imports
            if any(_matches_prefix(name, prefix) for prefix in high_level_prefixes)
        ]
        assert bad == [], f"{filename} must not depend on higher layers: {bad}"

    links_imports = _imported_targets(_parse_module(SRC_DIR / "_links.py"))
    rule_types = {
        "skillint._model.Finding",
        "skillint._model.Diagnostic",
        "skillint._model.Report",
        "skillint._model.Severity",
    }
    leaked = [name for name, _ in links_imports if name in rule_types]
    assert leaked == [], f"_links.py must stay a syntax/link layer, not build findings: {leaked}"

    cli_imports = _imported_targets(_parse_module(SRC_DIR / "cli.py"))
    build_types = {
        "skillint._build.BuildResult",
        "skillint._build.BuiltSkill",
        "skillint._build.BuiltFile",
    }
    cli_leaked = [name for name, _ in cli_imports if name in build_types]
    assert cli_leaked == [], (
        f"cli.py should orchestrate build_collection/write_build without constructing "
        f"build artifacts directly: {cli_leaked}"
    )


def test_domain_and_analysis_dataclasses_are_frozen_and_deeply_immutable() -> None:
    from skillint._reach import analyze

    data_modules = (
        "_model.py",
        "_links.py",
        "_python.py",
        "_codex.py",
        "_explain.py",
        "_preflight.py",
        "_reach.py",
        "_build.py",
        "_judge_types.py",
    )
    for filename in data_modules:
        tree = _parse_module(SRC_DIR / filename)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            for decorator in node.decorator_list:
                is_dc = (isinstance(decorator, ast.Name) and decorator.id == "dataclass") or (
                    isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Name)
                    and decorator.func.id == "dataclass"
                )
                if not is_dc:
                    continue
                assert isinstance(decorator, ast.Call), (
                    f"{filename}:{node.name} must use @dataclass(frozen=True, slots=True)"
                )
                kwargs = {
                    kw.arg: kw.value.value
                    for kw in decorator.keywords
                    if kw.arg is not None and isinstance(kw.value, ast.Constant)
                }
                assert kwargs.get("frozen") is True and kwargs.get("slots") is True, (
                    f"{filename}:{node.name} must use @dataclass(frozen=True, slots=True)"
                )

    skill = load_skill(TESTS_DIR / "build-fixtures" / "collection" / "demo")
    roots = [
        skill,
        analyze(skill),
        reference_graph(skill),
        lint_skill(skill),
        validate_skill(skill),
        build_skill(skill, Target.PI),
    ]
    seen: set[int] = set()

    def check_immutable(obj: object, path: str) -> None:
        if id(obj) in seen or obj is None or isinstance(obj, (str, bytes, int, float, bool)):
            return
        seen.add(id(obj))
        assert not isinstance(obj, (dict, list, set)), (
            f"Mutable container {type(obj).__name__} found in immutable result at {path}"
        )
        if is_dataclass(obj) and not isinstance(obj, type):
            for field in dataclass_fields(obj):
                check_immutable(getattr(obj, field.name), f"{path}.{field.name}")
        elif isinstance(obj, Mapping):
            for key, value in obj.items():
                check_immutable(key, f"{path}[key]")
                check_immutable(value, f"{path}[{key!r}]")
        elif isinstance(obj, (tuple, frozenset)):
            for index, item in enumerate(obj):
                check_immutable(item, f"{path}[{index}]")

    for root in roots:
        check_immutable(root, type(root).__name__)


def test_public_api_signatures_stay_backward_compatible() -> None:
    from skillint._reach import analyze

    # BuildResult keeps its 2-argument positional constructor; extra fields must be kw-only.
    result = BuildResult((), Report(()))
    assert result.ok
    build_params = list(inspect.signature(BuildResult).parameters.values())
    positional = [
        p.name
        for p in build_params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    assert positional == ["skills", "report"], (
        f"BuildResult extra fields must be keyword-only to preserve positional compatibility: {positional}"
    )

    # analyze(skill) stays callable with 1 positional argument.
    analyze_sig = inspect.signature(analyze)
    required = [
        p.name
        for p in analyze_sig.parameters.values()
        if p.default is inspect.Parameter.empty
        and p.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
    ]
    assert required == ["skill"], f"analyze() must stay callable as analyze(skill): {required}"

    # Verify core public call signatures accept their documented arguments cleanly.
    for fn, args, kwargs in (
        (load_skill, ("path",), ()),
        (lint_skill, ("skill",), ()),
        (validate_skill, ("skill",), ()),
        (validate_collection, ("skills",), ()),
        (reference_graph, ("skill",), ()),
        (judge, ("skills",), ("into", "oracle")),
        (build_skill, ("skill", "target"), ("available_skills",)),
        (build_collection, ("skills", "targets"), ()),
        (write_build, ("result", "out_dir"), ()),
    ):
        sig = inspect.signature(fn)
        for name in (*args, *kwargs):
            assert name in sig.parameters, f"{fn.__name__} missing expected parameter {name!r}"


def test_cli_build_usage_lists_every_target(capsys) -> None:
    from skillint.cli import run

    assert run(["build", "--help"]) == 0
    out = capsys.readouterr().out
    for target in Target:
        assert target.value in out, f"build --help usage omits target {target.value!r}: {out}"


def test_every_reported_rule_id_is_registered() -> None:
    from skillint._rules import rule_ids

    known = rule_ids() | set(judge_rule_ids())
    literal = re.compile(
        r'"((?:target|pi|claude-code|codex|build|skill|validate|judge)\.[a-z0-9-]+)"'
    )
    found: set[str] = set()
    for path in sorted(SRC_DIR.glob("*.py")):
        found.update(literal.findall(path.read_text(encoding="utf-8")))
    found.discard("skill.md")  # The file name the CLI looks for, not a rule.
    assert sorted(found - known) == [], "register new rule ids in skillint._rules"
