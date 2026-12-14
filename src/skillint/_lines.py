from __future__ import annotations

import re

_LINE_END = re.compile(r"\r\n?|\n")


def split_lines(text: str, *, keepends: bool = False) -> list[str]:
    if not keepends:
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if not lines[-1]:
            lines.pop()
        return lines

    lines = []
    start = 0
    for match in _LINE_END.finditer(text):
        end = match.end()
        lines.append(text[start:end])
        start = end
    if start < len(text):
        lines.append(text[start:])
    return lines


def line_column(text: str, index: int) -> tuple[int, int]:
    end = index
    if 0 < index < len(text) and text[index - 1] == "\r" and text[index] == "\n":
        end -= 1
    line = text.count("\n", 0, end) + 1
    previous = text.rfind("\n", 0, end)
    last_cr = text.rfind("\r", 0, end)
    if last_cr != -1:
        line += text.count("\r", 0, end) - text.count("\r\n", 0, end)
        previous = max(previous, last_cr)
    return line, index - previous
