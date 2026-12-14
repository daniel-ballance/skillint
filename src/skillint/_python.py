"""Static Python import information shared by reachability and dependency checks."""

import ast
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PythonImport:
    module: str
    line: int
    column: int
    relative: bool = False


def python_imports(text: str) -> tuple[PythonImport, ...]:
    try:
        tree = ast.parse(text)
    except SyntaxError, RecursionError, ValueError:
        return ()
    found: list[PythonImport] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append(PythonImport(alias.name, alias.lineno, alias.col_offset + 1))
        elif isinstance(node, ast.ImportFrom) and node.level <= 1:
            if node.module:
                found.append(
                    PythonImport(
                        node.module,
                        node.lineno,
                        node.col_offset + len("from ") + 1,
                        bool(node.level),
                    )
                )
            elif node.level == 1:
                for alias in node.names:
                    if alias.name != "*":
                        found.append(
                            PythonImport(alias.name, alias.lineno, alias.col_offset + 1, True)
                        )
    return tuple(found)
