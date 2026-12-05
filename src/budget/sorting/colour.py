# Copyright 2026 Therkel
"""How `sort` colours what it says: only when colour is asked for.

Each style is defined here and nowhere else: a heading, a suggestion, money
and a key to type.
"""

import ctypes
import re
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
from typing import Final

# The terminal's escape codes (ECMA-48).
_BOLD: Final = "\x1b[1m"
_RESET: Final = "\x1b[0m"
_RED: Final = "\x1b[31m"
_GREEN: Final = "\x1b[32m"
_YELLOW: Final = "\x1b[33m"

# A key to type, as `sort` writes one in its own lines: `[s]`, `[Enter]`.
_KEY: Final = re.compile(r"\[([^\]]+)\]")

# The Windows console API's names for standard output and for reading
# escape codes (`GetStdHandle`, `SetConsoleMode`).
_STD_OUTPUT_HANDLE: Final = -11
_VIRTUAL_TERMINAL_PROCESSING: Final = 0x0004

_ON: Final[ContextVar[bool]] = ContextVar("colour", default=False)


def wanted(environ: Mapping[str, str], *, terminal: bool) -> bool:
    """Say whether to colour output going to a terminal, or elsewhere.

    A terminal gets colour unless it is a dumb one; anywhere else, such as a
    file or a pipe, only when `FORCE_COLOR` asks. A non-empty `NO_COLOR`
    (no-color.org) refuses it, whatever else asks.
    """
    if environ.get("NO_COLOR"):
        return False
    if environ.get("FORCE_COLOR"):
        return True
    return terminal and environ.get("TERM") != "dumb"


def let_the_console_colour() -> None:
    """Ask a Windows console to read escape codes, which it prints as text by default.

    Windows Terminal already reads them; an older console window needs
    virtual terminal processing turned on for this process's output. Where
    no console is attached, nothing changes.
    """
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        output = kernel32.GetStdHandle(_STD_OUTPUT_HANDLE)
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(output, ctypes.byref(mode)):
            kernel32.SetConsoleMode(output, mode.value | _VIRTUAL_TERMINAL_PROCESSING)


@contextmanager
def colouring(*, on: bool) -> Iterator[None]:
    """Colour what is styled inside, or leave it plain."""
    token = _ON.set(on)
    try:
        yield
    finally:
        _ON.reset(token)


def _paint(style: str, text: str) -> str:
    """Return the text in the style when colouring, else as it is."""
    return f"{style}{text}{_RESET}" if _ON.get() else text


def key(typed: str) -> str:
    """Return a key to type, in brackets, yellow."""
    return _paint(_YELLOW, f"[{typed}]")


def keys(text: str) -> str:
    """Return one of `sort`'s own lines with each bracketed key in it yellow.

    Only for text `sort` writes itself: a bracket in a household's text is
    no key.
    """
    return _KEY.sub(lambda found: key(found[1]), text)


def heading(text: str) -> str:
    """Return a heading, bold."""
    return _paint(_BOLD, text)


def suggested(text: str) -> str:
    """Return what Enter would answer, green."""
    return _paint(_GREEN, text)


def money(amount: Decimal) -> str:
    """Return an amount as written: money out red, money in green, zero plain."""
    if amount < 0:
        return _paint(_RED, str(amount))
    if amount > 0:
        return _paint(_GREEN, str(amount))
    return str(amount)
