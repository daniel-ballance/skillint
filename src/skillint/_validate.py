from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import PurePosixPath

from skillint._lines import line_column, split_lines
from skillint._links import MARKDOWN_SUFFIXES
from skillint._model import (
    SKILL_MD,
    Finding,
    Skill,
    SkillFile,
    SkillMdFenced,
    _at,
    is_legal_root,
)
from skillint._reach import SkillAnalysis

_QUOTED_SPAN = re.compile(r"`[^`]*`|\"[^\"]*\"|(?<![A-Za-z0-9])'[^']*'(?![A-Za-z0-9])")
_TRIGGER = re.compile(
    r"\b(?:when|whenever|triggers?|triggered)\b"
    r"|\buse\s+(?:(?:this|the)\s+skill\s+|it\s+)?(?:for|to|on|if)\b"
    r"|\bif\s+the\s+user\b"
    r"|\bapply\s+(?:to|before|after|during)\b",
    re.IGNORECASE,
)
_VAGUE_PHRASE = re.compile(
    r"helps with|does stuff|processes data|handles files|works with files",
    re.IGNORECASE,
)
_VAGUE_MIN_WORDS = 8
_CONTENTS_HEADING = re.compile(
    r"^#{1,6}\s+.*\b(?:table of contents|contents)\b",
    re.IGNORECASE,
)
_TOC_LINE_MAX = 100
_TOC_HEAD = 40
_TOC_ANCHORS = 3
_TOKEN_LIMIT = 5000
_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
# A four-digit quantity such as "by 2000 tokens" is not a year.
_UNITS = (
    "tokens?|lines?|characters?|chars?|bytes?|kb|mb|gb|words?|ms|milliseconds?|seconds?"
    "|px|pixels?|points?|items?|rows?|columns?|records?|files?|entries|steps?|iterations?"
    "|requests?|users?|percent|times|units?|dollars?|usd|eur"
)
_DATED = re.compile(
    rf"\b(?:before|after|until|since|as of|by)\s+"
    rf"(?:(?:{_MONTHS})\s+(?:\d{{1,2}},?\s+)?)?"
    rf"(?:19|20)\d{{2}}\b"
    rf"(?!\s*(?:%|x\b|(?:{_UNITS})\b))",
    re.IGNORECASE,
)
_GENERIC_NAMES = frozenset(
    {
        "helper",
        "helpers",
        "util",
        "utils",
        "tool",
        "tools",
        "document",
        "documents",
        "docs",
        "data",
        "files",
        "misc",
        "stuff",
        "common",
    }
)
_APOSTROPHE = "['’]"
# "Phase I" and "Type I" count in Roman numerals, and "I/O" is not a pronoun.
_NUMBERED = (
    "Phase",
    "Type",
    "Part",
    "Stage",
    "Class",
    "Tier",
    "Level",
    "Grade",
    "Category",
    "Section",
    "Chapter",
    "Volume",
    "Appendix",
    "Schedule",
    "Title",
)
_NOT_NUMERAL = "".join(rf"(?<!{noun} )(?<!{noun.lower()} )" for noun in _NUMBERED)
_PERSON = re.compile(
    rf"(?<![\w/-])(?:"
    rf"I{_APOSTROPHE}m|I{_APOSTROPHE}ll|I{_APOSTROPHE}ve|{_NOT_NUMERAL}I(?!/)"
    rf"|(?i:me|my|we|our|you|your)"
    rf")(?![\w-])"
)


def time_sensitive(skill: Skill) -> tuple[Finding, ...]:
    found: list[Finding] = []
    for file in skill.files:
        if file.text is None or file.path.suffix not in MARKDOWN_SUFFIXES:
            continue
        for number, line in _visible_markdown_lines(file.text, _body_start(skill, file)):
            for match in _DATED.finditer(line):
                found.append(
                    Finding(
                        f"dated conditional '{match.group(0)}'",
                        file.path.as_posix(),
                        number,
                        match.start() + 1,
                    )
                )
    return tuple(found)


def _body_start(skill: Skill, file: SkillFile) -> int:
    document = skill.skill_md
    if file.path == SKILL_MD and isinstance(document, SkillMdFenced):
        return document.body_start_line
    return 1


def _visible_markdown_lines(text: str, start_line: int) -> list[tuple[int, str]]:
    visible: list[tuple[int, str]] = []
    fence: str | None = None
    details = False
    for number, line in enumerate(split_lines(text), start=1):
        if number < start_line:
            continue
        stripped = line.strip()
        marker = _fence_char(stripped)
        if fence is not None:
            if marker == fence:
                fence = None
            continue
        if marker is not None:
            fence = marker
            continue
        if stripped.startswith("<details"):
            details = True
            continue
        if stripped.startswith("</details>"):
            details = False
            continue
        if details:
            continue
        visible.append((number, line))
    return visible


def _fence_char(stripped: str) -> str | None:
    if stripped.startswith("```"):
        return "`"
    if stripped.startswith("~~~"):
        return "~"
    return None


def skill_md_tokens(skill: Skill) -> tuple[Finding, ...]:
    document = skill.skill_md
    if not isinstance(document, SkillMdFenced):
        return ()
    tokens = len(document.body) // 4
    if tokens <= _TOKEN_LIMIT:
        return ()
    return (
        Finding(
            f"SKILL.md body is about {tokens} tokens",
            SKILL_MD.as_posix(),
            document.body_start_line,
            1,
        ),
    )


def reference_depth(skill: Skill, analysis: SkillAnalysis) -> tuple[Finding, ...]:
    graph = analysis.graph
    files = {file.path: file for file in skill.files}
    found: list[Finding] = []
    for path, hop in graph.hops.items():
        if hop not in (2, 3) or path in graph.dev_only or is_legal_root(path):
            continue
        file = files.get(path)
        if file is None or file.path.suffix not in MARKDOWN_SUFFIXES:
            continue
        found.append(Finding(f"file is {hop} hops from SKILL.md", path.as_posix()))
    return tuple(found)


def reference_toc(skill: Skill) -> tuple[Finding, ...]:
    found: list[Finding] = []
    for file in skill.files:
        if (
            file.path == SKILL_MD
            or file.text is None
            or file.path.suffix not in MARKDOWN_SUFFIXES
            or is_legal_root(file.path)
        ):
            continue
        lines = split_lines(file.text)
        if len(lines) <= _TOC_LINE_MAX or _has_contents(lines[:_TOC_HEAD]):
            continue
        found.append(
            Finding(
                f"file is {len(lines)} lines and has no contents section in the first {_TOC_HEAD} lines",
                file.path.as_posix(),
            )
        )
    return tuple(found)


def _has_contents(lines: list[str]) -> bool:
    if any(_CONTENTS_HEADING.search(line) for line in lines):
        return True
    return sum(line.count("](#") for line in lines) >= _TOC_ANCHORS


def name_generic(skill: Skill) -> tuple[Finding, ...]:
    field = skill.frontmatter_text("name")
    if field is None or field.value not in _GENERIC_NAMES:
        return ()
    return (_at(field, f"name '{field.value}' is generic"),)


def description_vague(skill: Skill) -> tuple[Finding, ...]:
    field = skill.frontmatter_text("description")
    if field is None or not field.value:
        return ()
    words = field.value.split()
    if len(words) < _VAGUE_MIN_WORDS:
        return (
            _at(
                field,
                f"description has {len(words)} words. Write at least {_VAGUE_MIN_WORDS}.",
            ),
        )
    match = _VAGUE_PHRASE.search(field.value)
    if match is None:
        return ()
    return (_at(field, f"description contains '{match.group(0)}'"),)


def description_when(skill: Skill) -> tuple[Finding, ...]:
    field = skill.frontmatter_text("description")
    if field is None or not field.value or _TRIGGER.search(field.value):
        return ()
    return (_at(field, "description has no trigger clause"),)


def description_person(skill: Skill) -> tuple[Finding, ...]:
    field = skill.frontmatter_text("description")
    if field is None or not field.value:
        return ()
    match = _PERSON.search(_QUOTED_SPAN.sub(" ", field.value))
    if match is None:
        return ()
    return (
        _at(
            field,
            f"description uses '{match.group(0)}'. Write it in third person, such as 'Use when X'",
        ),
    )


_JS_SUFFIXES = frozenset({".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts"})
_JS_TOKEN = re.compile(
    r"//[^\r\n]*"
    r"|/\*[\s\S]*?\*/"
    r"|'(?:\\.|[^'\\])*'"
    r'|"(?:\\.|[^"\\])*"'
    r"|`(?:\\.|[^`\\])*`"
)
_JS_FROM = re.compile(
    r"""\b(?:import|export)\b(?:(?!\b(?:import|export)\b)[^;])*?\bfrom\s*['"]([^'"]+)['"]"""
)
_JS_BARE = re.compile(r"""\bimport\s*['"]([^'"]+)['"]""")
_JS_DYNAMIC = re.compile(r"""\bimport\s*\(\s*['"]([^'"]+)['"]""")
_JS_REQUIRE = re.compile(r"""\brequire\s*\(\s*['"]([^'"]+)['"]""")
_PEP723 = re.compile(r"(?m)^# /// script[ \t]*\n(?P<body>(?:#[^\n]*\n)*?)# ///[ \t]*$")
_REQUIREMENT_SPLIT = re.compile(r"[<>=!~;\s\[]")
_PACKAGE_SEPARATOR = re.compile(r"[-_.]+")
_LEGACY_IMPORT_PACKAGES = {
    "yaml": "pyyaml",
    "pil": "pillow",
    "cv2": "opencv-python",
    "bs4": "beautifulsoup4",
    "sklearn": "scikit-learn",
}
_IMPORT_PACKAGES = {
    **_LEGACY_IMPORT_PACKAGES,
    "dotenv": "python-dotenv",
    "dateutil": "python-dateutil",
    "docx": "python-docx",
    "pptx": "python-pptx",
    "fitz": "pymupdf",
    "jwt": "pyjwt",
    "git": "gitpython",
    "attr": "attrs",
    "crypto": "pycryptodome",
    "magic": "python-magic",
    "jose": "python-jose",
    "multipart": "python-multipart",
    "googleapiclient": "google-api-python-client",
    "serial": "pyserial",
    "usb": "pyusb",
    "wx": "wxpython",
    "socks": "pysocks",
}
_PACKAGE_IMPORTS = {package: module for module, package in _IMPORT_PACKAGES.items()}
_LEGACY_PACKAGE_IMPORTS = {package: module for module, package in _LEGACY_IMPORT_PACKAGES.items()}
_NODE_BUILTINS = frozenset(
    """
    assert assert/strict async_hooks buffer child_process cluster console constants
    crypto dgram diagnostics_channel dns dns/promises domain events fs fs/promises
    http http2 https inspector inspector/promises module net os path path/posix
    path/win32 perf_hooks process punycode querystring readline readline/promises
    repl stream stream/consumers stream/promises stream/web string_decoder sys
    timers timers/promises tls trace_events tty url util util/types v8 vm wasi
    worker_threads zlib
    """.split()
)


_UNINFORMATIVE = re.compile(
    r"^(?:doc|file|untitled|temp|tmp|new)\d*$|^(?:misc|stuff)$",
    re.IGNORECASE,
)
_SCRIPT_SUFFIXES = frozenset(
    {
        ".py",
        ".sh",
        ".bash",
        ".zsh",
        ".js",
        ".mjs",
        ".cjs",
        ".ts",
        ".mts",
        ".rb",
        ".pl",
        ".ps1",
    }
)
_RUN_CUE = re.compile(
    r"\b(?:python3|python|node|bun|deno|npx|bash|sh|run|execute)\b",
    re.IGNORECASE,
)


_EVALS_PATH = PurePosixPath("evals/evals.json")
_EVAL_TOP_KEYS = frozenset({"skill_name", "evals"})
# Anthropic's skill-creator writes `expectations` where agentskills.io writes `assertions`.
_EVAL_LISTS = ("files", "assertions", "expectations")
_EVAL_CASE_KEYS = frozenset({"id", "prompt", "expected_output", *_EVAL_LISTS})
_EVAL_REQUIRED = frozenset({"id", "prompt", "expected_output"})


def evals(skill: Skill) -> tuple[Finding, ...]:
    file = next((item for item in skill.files if item.path == _EVALS_PATH), None)
    if file is None:
        return ()
    if file.text is None:
        return (_evals_finding("evals/evals.json is not valid JSON"),)
    try:
        data = json.loads(file.text)
    except json.JSONDecodeError:
        return (_evals_finding("evals/evals.json is not valid JSON"),)
    problem = _evals_problem(data)
    if problem is not None:
        return (_evals_finding(f"evals/evals.json does not match the eval schema: {problem}"),)
    found: list[Finding] = []
    cases = data["evals"]
    if len(cases) < 3:
        found.append(
            _evals_finding(f"evals/evals.json has {len(cases)} cases. Provide at least 3.")
        )
    name = _skill_name(skill)
    if data["skill_name"] != name:
        found.append(
            _evals_finding(
                f"evals/evals.json skill_name '{data['skill_name']}' must equal '{name}'"
            )
        )
    present = {item.path for item in skill.files}
    for case in cases:
        for listed in case.get("files", []):
            if PurePosixPath(listed) not in present:
                found.append(_evals_finding(f"evals/evals.json lists missing file '{listed}'"))
    return tuple(found)


def _evals_finding(message: str) -> Finding:
    return Finding(message, _EVALS_PATH.as_posix())


def _evals_problem(data: object) -> str | None:
    if not isinstance(data, dict):
        return "the top level must be an object"
    problem = _key_problem(set(data), _EVAL_TOP_KEYS, _EVAL_TOP_KEYS)
    if problem is not None:
        return problem
    if not isinstance(data["skill_name"], str):
        return "skill_name must be a string"
    if not isinstance(data["evals"], list):
        return "evals must be a list"
    for number, item in enumerate(data["evals"], start=1):
        problem = _case_problem(item)
        if problem is not None:
            return f"case {number}: {problem}"
    return None


def _key_problem(
    found: set[object], required: frozenset[str], allowed: frozenset[str]
) -> str | None:
    missing = sorted(required - found)
    if missing:
        return f"missing key '{missing[0]}'"
    unknown = sorted(str(key) for key in found - allowed)
    if unknown:
        return f"unknown key '{unknown[0]}'"
    return None


def _case_problem(item: object) -> str | None:
    if not isinstance(item, dict):
        return "must be an object"
    problem = _key_problem(set(item), _EVAL_REQUIRED, _EVAL_CASE_KEYS)
    if problem is not None:
        return problem
    if isinstance(item["id"], bool) or not isinstance(item["id"], (str, int)):
        return "id must be a string or an integer"
    for key in ("prompt", "expected_output"):
        if not isinstance(item[key], str):
            return f"{key} must be a string"
    for key in _EVAL_LISTS:
        if key in item and not _string_list(item[key]):
            return f"{key} must be a list of strings"
    return None


def _string_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _skill_name(skill: Skill) -> str:
    field = skill.frontmatter_text("name")
    return field.value if field is not None else ""


def file_name(skill: Skill, analysis: SkillAnalysis) -> tuple[Finding, ...]:
    graph = analysis.graph
    found: list[Finding] = []
    for file in skill.files:
        if is_legal_root(file.path) or file.path in graph.dev_only:
            continue
        stem = file.path.stem
        if _UNINFORMATIVE.fullmatch(stem) is None:
            continue
        found.append(Finding(f"file name '{stem}' is uninformative", file.path.as_posix()))
    return tuple(found)


def script_intent(skill: Skill, analysis: SkillAnalysis) -> tuple[Finding, ...]:
    graph = analysis.graph
    files = {file.path: file for file in skill.files}
    by_target: dict[PurePosixPath, list] = {}
    for mention in graph.mentions:
        source = files.get(mention.source)
        if source is None or source.path.suffix not in MARKDOWN_SUFFIXES:
            continue
        if not _is_script(mention.target, files.get(mention.target)):
            continue
        by_target.setdefault(mention.target, []).append(mention)
    found: list[Finding] = []
    for mentions in by_target.values():
        if any(_mention_has_cue(files, mention) for mention in mentions):
            continue
        first = min(mentions, key=lambda item: (item.source.as_posix(), item.line, item.column))
        found.append(
            Finding(
                "script is named without a run cue. Say how to run it",
                first.source.as_posix(),
                first.line,
                first.column,
            )
        )
    return tuple(found)


def _is_script(path: PurePosixPath, file: SkillFile | None) -> bool:
    if _shebang(file):
        return True
    return "scripts" in path.parts[:-1] and path.suffix in _SCRIPT_SUFFIXES


def _shebang(file: SkillFile | None) -> bool:
    return file is not None and file.text is not None and file.text.startswith("#!")


def _mention_has_cue(files: dict[PurePosixPath, SkillFile], mention) -> bool:
    if mention.spelling.startswith("./"):
        return True
    file = files.get(mention.source)
    if file is None or file.text is None:
        return False
    lines = split_lines(file.text)
    if mention.line < 1 or mention.line > len(lines):
        return False
    line = lines[mention.line - 1].replace(mention.spelling, " ", 1)
    return _RUN_CUE.search(line) is not None


def script_dependencies(skill: Skill, analysis: SkillAnalysis) -> tuple[Finding, ...]:
    graph = analysis.graph
    texts = [_body_text(skill), _compatibility_text(skill)]
    declared, python_declared = _declared_names(skill, analysis)
    found: list[Finding] = []
    undocumented: dict[tuple[bool, str], tuple[tuple[str, int, int], set[str]]] = {}
    for file in skill.files:
        if file.path in graph.dev_only or file.text is None:
            continue
        python = file.path.suffix == ".py"
        if python:
            imports = tuple(
                (item.module.split(".")[0], item.line, item.column)
                for item in analysis.imports[file.path]
                if not item.relative
            )
        elif file.path.suffix in _JS_SUFFIXES:
            imports = _js_imports(file.text)
        else:
            continue
        if not imports:
            continue
        inline = _pep723_names(file.text)
        if python:
            file_declared = python_declared | {_normalize_package(name) for name in inline}
        else:
            file_declared = declared | inline
        for name, line, column in imports:
            if python and _python_provided(name, skill):
                continue
            if _documented(name, texts, file_declared, python=python):
                continue
            first, others = undocumented.setdefault(
                (python, name), ((file.path.as_posix(), line, column), set())
            )
            if first[0] != file.path.as_posix():
                others.add(file.path.as_posix())
    # One finding per package, at its first import, however many files import it.
    for (_, name), ((path, line, column), others) in undocumented.items():
        more = ""
        if others:
            more = (
                f"; {len(others)} more {'file imports' if len(others) == 1 else 'files import'} it"
            )
        found.append(
            Finding(f"imports '{name}', which is not documented{more}", path, line, column)
        )
    return tuple(found)


def _js_imports(text: str) -> tuple[tuple[str, int, int], ...]:
    source = _strip_js_comments(text)
    found: list[tuple[str, int, int]] = []
    for pattern in (_JS_FROM, _JS_BARE, _JS_DYNAMIC, _JS_REQUIRE):
        for match in pattern.finditer(source):
            specifier = match.group(1)
            if _js_provided(specifier):
                continue
            line, column = line_column(source, match.start(1))
            found.append((_js_package(specifier), line, column))
    return tuple(found)


def _strip_js_comments(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if token.startswith(("//", "/*")):
            return re.sub(r"[^\r\n]", " ", token)
        return token

    return _JS_TOKEN.sub(replace, text)


def _js_provided(specifier: str) -> bool:
    if specifier.startswith((".", "/", "node:")):
        return True
    package = _js_package(specifier)
    return specifier in _NODE_BUILTINS or package in _NODE_BUILTINS


def _js_package(specifier: str) -> str:
    if specifier.startswith("@"):
        scope, _, rest = specifier.partition("/")
        name, _, _subpath = rest.partition("/")
        return f"{scope}/{name}" if name else specifier
    return specifier.split("/", 1)[0]


def _python_provided(name: str, skill: Skill) -> bool:
    return name in sys.stdlib_module_names or _local_python(name, skill)


def _local_python(name: str, skill: Skill) -> bool:
    for file in skill.files:
        if file.path.suffix != ".py":
            continue
        if file.path.stem == name or name in file.path.parent.parts:
            return True
    return False


def _documented(module: str, texts: list[str], declared: set[str], *, python: bool) -> bool:
    names = _aliases(module, python=python)
    if names & declared:
        return True
    return any(_named(text, name, python=python) for text in texts for name in names if text)


def _aliases(module: str, *, python: bool) -> set[str]:
    key = _normalize_package(module) if python else module.casefold()
    names = {key}
    packages = _IMPORT_PACKAGES if python else _LEGACY_IMPORT_PACKAGES
    imports = _PACKAGE_IMPORTS if python else _LEGACY_PACKAGE_IMPORTS
    package = packages.get(key)
    if package is not None:
        names.add(package)
    imported = imports.get(key)
    if imported is not None:
        names.add(imported)
    return names


def _normalize_package(name: str) -> str:
    return _PACKAGE_SEPARATOR.sub("-", name).lower()


# Package names that are also everyday words. "Handle user requests" documents nothing.
_PROSE_WORDS = frozenset(
    """
    arrow attr bottle chalk click colors commander debug express fabric fire flask future
    git glob got invoke magic marked mock moment nose once open ora request requests rich
    serial sh sharp six
    """.split()
)
_DEPENDENCY_CUE = re.compile(
    r"\b(?:pip|uv|npm|pnpm|yarn|bun|install\w*|requires?|required|depend\w*|packages?"
    r"|librar(?:y|ies)|modules?|import\w*|uses|using)\b",
    re.IGNORECASE,
)


def _named(text: str, name: str, *, python: bool) -> bool:
    spelling = r"[-_.]+".join(map(re.escape, name.split("-"))) if python else re.escape(name)
    pattern = re.compile(rf"(?<![A-Za-z0-9_@]){spelling}(?![A-Za-z0-9_-])", re.IGNORECASE)
    if name not in _PROSE_WORDS:
        return pattern.search(text) is not None
    # An everyday word names a package only in code or beside a word about dependencies.
    for line in split_lines(text):
        for match in pattern.finditer(line):
            in_code = line[: match.start()].count("`") % 2 == 1
            if in_code or _DEPENDENCY_CUE.search(line):
                return True
    return False


def _body_text(skill: Skill) -> str:
    document = skill.skill_md
    if isinstance(document, SkillMdFenced):
        return document.body
    return ""


def _compatibility_text(skill: Skill) -> str:
    field = skill.frontmatter_text("compatibility")
    return field.value if field is not None else ""


def _declared_names(skill: Skill, analysis: SkillAnalysis) -> tuple[set[str], set[str]]:
    found: set[str] = set()
    python_only: set[str] = set()
    for file in skill.files:
        if file.path in analysis.graph.dev_only or file.text is None:
            continue
        if file.path.name == "requirements.txt":
            found.update(_requirement_names(file.text))
        elif file.path.name == "package.json":
            found.update(_package_json_names(file.text))
        elif file.path.name == "pyproject.toml":
            python_only.update(_pyproject_names(file.text))
    return found, {_normalize_package(name) for name in found | python_only}


def _requirement_names(text: str) -> set[str]:
    found: set[str] = set()
    for line in split_lines(text):
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "-")):
            continue
        found.add(_requirement_name(stripped))
    return found


def _requirement_name(value: str) -> str:
    return _REQUIREMENT_SPLIT.split(value, maxsplit=1)[0].strip().casefold()


def _package_json_names(text: str) -> set[str]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return set()
    if not isinstance(data, dict):
        return set()
    found: set[str] = set()
    for key in ("dependencies", "optionalDependencies", "peerDependencies"):
        deps = data.get(key)
        if isinstance(deps, dict):
            found.update(name.casefold() for name in deps if isinstance(name, str))
    return found


def _pyproject_names(text: str) -> set[str]:
    try:
        project = tomllib.loads(text).get("project")
    except tomllib.TOMLDecodeError:
        return set()
    if not isinstance(project, dict):
        return set()
    found = _dependency_names(project.get("dependencies"))
    optional = project.get("optional-dependencies")
    if isinstance(optional, dict):
        for group in optional.values():
            found.update(_dependency_names(group))
    return found


def _pep723_names(text: str) -> set[str]:
    if "\r" in text:
        text = "\n".join(split_lines(text))
    match = _PEP723.search(text)
    if match is None:
        return set()
    lines = []
    for line in split_lines(match.group("body")):
        if line.startswith("# "):
            lines.append(line[2:])
        elif line.startswith("#"):
            lines.append(line[1:])
    try:
        data = tomllib.loads("\n".join(lines) + "\n")
    except tomllib.TOMLDecodeError:
        return set()
    return _dependency_names(data.get("dependencies"))


def _dependency_names(dependencies: object) -> set[str]:
    if not isinstance(dependencies, list):
        return set()
    return {_requirement_name(item) for item in dependencies if isinstance(item, str)}
