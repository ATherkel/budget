# Copyright 2026 Therkel
"""Colour for terminal output, on only where a person reads it on a screen."""

import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TextIO

BOLD = "1"
GREEN = "32"
RED = "31"
YELLOW = "33"

# A key to type in a prompt: `[Enter]`, `[s]`, `[7]`, `[?]` or `[y/N, b back]`.
# Longer brackets, such as the `[default]` marker, are not keys.
_KEY = re.compile(r"\[(?:Enter|\d+|[a-z?/]|y/N, b back)\]")

_ON: ContextVar[bool] = ContextVar("colour", default=False)


def wanted(stream: TextIO, environ: Mapping[str, str]) -> bool:
    """Say whether output to the stream should be in colour.

    A screen gets it and a pipe does not, unless `FORCE_COLOR` is set. A
    non-empty `NO_COLOR` turns it off whatever else is set.
    """
    if environ.get("NO_COLOR"):
        return False
    if environ.get("FORCE_COLOR"):
        return True
    return stream.isatty() and environ.get("TERM") != "dumb"


@contextmanager
def painting(*, on: bool) -> Iterator[None]:
    """Paint what `paint` is given while the block runs, if `on`."""
    token = _ON.set(on)
    try:
        yield
    finally:
        _ON.reset(token)


def paint(text: str, style: str) -> str:
    """Return the text in the style, or as it is while colour is off."""
    return f"\x1b[{style}m{text}\x1b[0m" if _ON.get() else text


def keys(prompt: str) -> str:
    """Return the prompt with each key to type in yellow."""
    return _KEY.sub(lambda key: paint(key.group(), YELLOW), prompt)
