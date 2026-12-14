"""Codex manifest validation against an already loaded skill snapshot."""

from dataclasses import dataclass
from pathlib import PurePosixPath

from skillint._model import Diagnostic, MappingValue, Missing, Severity, Skill, YamlError
from skillint._parse import parse_yaml_mapping

MANIFEST = PurePosixPath("agents/openai.yaml")


@dataclass(frozen=True, slots=True)
class CodexFiles:
    paths: frozenset[PurePosixPath] = frozenset()
    diagnostics: tuple[Diagnostic, ...] = ()


def codex_files(skill: Skill) -> CodexFiles:
    files = {file.path: file for file in skill.files}
    manifest = files.get(MANIFEST)
    if manifest is None:
        return CodexFiles()
    paths = {MANIFEST}
    diagnostics: list[Diagnostic] = []

    def error(rule: str, message: str, line: int, column: int) -> None:
        diagnostics.append(
            Diagnostic(
                Severity.ERROR,
                rule,
                skill.display_root,
                str(MANIFEST),
                line,
                column,
                message,
            )
        )

    if manifest.text is None:
        error("codex.manifest", "expected a readable UTF-8 YAML file", 1, 1)
        return CodexFiles(frozenset(paths), tuple(diagnostics))

    data = parse_yaml_mapping(manifest.text, first_line=1, label="manifest")
    if isinstance(data, YamlError):
        error(
            "codex.manifest",
            data.message,
            data.line,
            data.column,
        )
        return CodexFiles(frozenset(paths), tuple(diagnostics))

    for section in ("interface", "policy"):
        field = data.field(section)
        if isinstance(field, Missing):
            continue
        if not isinstance(field, MappingValue):
            error("codex.manifest", f"{section} must be a mapping", field.line, field.column)
            continue
        for entry in field.entries:
            key = f"{section}.{entry.key}"
            if key == "policy.allow_implicit_invocation" and not isinstance(entry.value, bool):
                error(
                    "codex.manifest",
                    f"{key} must be a boolean",
                    entry.value_line,
                    entry.value_column,
                )
            if key not in ("interface.icon_small", "interface.icon_large"):
                continue
            path = _icon_path(entry.value)
            if path is None:
                error(
                    "codex.icon",
                    f"{key} must name a skill-relative file under assets/",
                    entry.value_line,
                    entry.value_column,
                )
            elif (icon := files.get(path)) is None or (icon.raw is None and icon.text is None):
                error(
                    "codex.icon",
                    f"{key} cannot read {str(path)!r} in this skill",
                    entry.value_line,
                    entry.value_column,
                )
            else:
                paths.add(path)
    return CodexFiles(frozenset(paths), tuple(diagnostics))


def _icon_path(value: object) -> PurePosixPath | None:
    if not isinstance(value, str) or any(c in value for c in "\\\0:"):
        return None
    path = PurePosixPath(value)
    if (
        len(path.parts) < 2
        or path.parts[0] != "assets"
        or ".." in path.parts
        or value.endswith("/")
    ):
        return None
    return path
