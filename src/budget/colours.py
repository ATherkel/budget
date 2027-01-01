# Copyright 2026 Therkel
"""Colour for terminal output, on only where a person reads it on a screen."""

import ctypes
import re
import sys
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
_KEY = re.compile(r"\[(?:Enter|\d+|[a-z?]|/text|y/N, b back)\]")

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
    if on:
        _let_windows_console_show_colour()
    token = _ON.set(on)
    try:
        yield
    finally:
        _ON.reset(token)


def _let_windows_console_show_colour() -> None:
    """Switch an older Windows console to reading colour codes as colour.

    Windows Terminal reads them already; the classic console shows them as
    raw text until its virtual terminal mode is on. A stream that is no
    console keeps its mode. Checked by hand, in a classic console window.
    """
    if sys.platform != "win32":
        return
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.GetStdHandle(_STANDARD_OUTPUT)
    mode = ctypes.c_uint32()
    if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        kernel32.SetConsoleMode(handle, mode.value | _VIRTUAL_TERMINAL_PROCESSING)


# The Windows console API's names for standard output and its colour mode.
_STANDARD_OUTPUT = -11
_VIRTUAL_TERMINAL_PROCESSING = 0x0004


def paint(text: str, style: str) -> str:
    """Return the text in the style, or as it is while colour is off."""
    return f"\x1b[{style}m{text}\x1b[0m" if _ON.get() else text


def keys(prompt: str) -> str:
    """Return the prompt with each key to type in yellow."""
    return _KEY.sub(lambda key: paint(key.group(), YELLOW), prompt)
