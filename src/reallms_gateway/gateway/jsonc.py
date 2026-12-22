"""Minimal stdlib-only JSONC parsing.

Strips ``//`` line comments and ``/* */`` block comments (string-aware:
markers inside string literals are preserved), removes trailing commas,
then defers to :func:`json.loads`. Malformed input raises
:class:`JsoncError` (a :class:`ValueError`) naming the line. No new
runtime dependency: the runtime stays FastAPI/Uvicorn/HTTPX only.
"""

from __future__ import annotations

import json


class JsoncError(ValueError):
    """Malformed JSONC input (unterminated comment or string literal)."""


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def loads(text: str):
    """Parse JSONC ``text``; raises :class:`JsoncError` or
    :class:`json.JSONDecodeError` on malformed input."""
    out: list[str] = []
    in_string = False
    string_line = 0
    pending_comma: int | None = None  # index in out of a maybe-trailing ","
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if in_string:
            if ch == "\\" and i + 1 < n:
                out.append(ch)
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            out.append(ch)
            i += 1
            continue
        if ch == '"':
            in_string = True
            string_line = _line_of(text, i)
            pending_comma = None
            out.append(ch)
            i += 1
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end < 0:
                raise JsoncError(
                    f"unterminated block comment starting at line "
                    f"{_line_of(text, i)}")
            i = end + 2
        elif ch == ",":
            pending_comma = len(out)
            out.append(ch)
            i += 1
        elif ch in "}]":
            if pending_comma is not None:
                del out[pending_comma]
                pending_comma = None
            out.append(ch)
            i += 1
        elif ch in " \t\r\n":
            out.append(ch)
            i += 1
        else:
            pending_comma = None
            out.append(ch)
            i += 1
    if in_string:
        raise JsoncError(
            f"unterminated string literal opened at line {string_line}")
    return json.loads("".join(out))
