# Copyright 2026 Therkel
"""Terminal style, choices and paging for sort."""

import ctypes
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
from typing import Final, Literal

from budget.sorting.reports import say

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


def _paint(style: int, text: str) -> str:
    """Return the text in the style when colouring, else as it is."""
    return f"\x1b[{style}m{text}\x1b[0m" if _ON.get() else text


def key(typed: str) -> str:
    """Return a key to type, in brackets, yellow."""
    return _paint(33, f"[{typed}]")


def keys(text: str) -> str:
    """Return one of `sort`'s own lines with each bracketed key in it yellow.

    Only for text `sort` writes itself: a bracket in a household's text is
    no key.
    """
    return re.sub(r"\[([^\]]+)\]", lambda found: key(found[1]), text)


def heading(text: str) -> str:
    """Return a heading, bold."""
    return _paint(1, text)


def suggested(text: str) -> str:
    """Return what Enter would answer, green."""
    return _paint(32, text)


def money(amount: Decimal) -> str:
    """Return an amount as written: money out red, money in green, zero plain."""
    if amount < 0:
        return _paint(31, str(amount))
    if amount > 0:
        return _paint(32, str(amount))
    return str(amount)


BACK: Final = "b"


def ask(prompt: str, count: int, letters: str = "b") -> str:
    """Accept only a displayed number or shortcut."""
    options = [*([f"1-{count}"] if count else []), *letters]
    while True:
        typed = input(prompt).strip().lower()
        if typed in letters and len(typed) == 1:
            return typed
        if typed.isdecimal() and len(typed.lstrip("0")) <= len(str(count)):
            number = int(typed.lstrip("0") or "0")
            if 1 <= number <= count:
                return str(number)
        say(f"Enter {', '.join(options[:-1])} or {options[-1]}.")


def choose(
    labels: Sequence[str],
    prompt: str,
    *,
    back: str = "Back",
    blocked: tuple[int, str] | None = None,
) -> int | None:
    """Return a zero-based choice, or None for the last item and b."""
    items = [*labels, f"{back} (or b)"]
    say(*_numbered(items))
    while (typed := ask(prompt, len(items))) not in {BACK, str(len(items))}:
        index = int(typed) - 1
        if blocked is None or index != blocked[0]:
            return index
        say(blocked[1])
    return None


def paged(
    title: str,
    labels: Sequence[str],
    prompt: str,
    *,
    size: int = 6,
    mode: Literal["inspect", "priority", "pick"] = "pick",
) -> int | None:
    """Pick a row across pages. For priority, x selects the slot after all rows."""
    pages = max(1, -(-len(labels) // size))
    inspect = mode == "inspect"
    exact = mode == "priority"
    hint = "" if inspect else "a number; "
    if exact:
        hint += "x exact priority; "
    letters = "npxb" if exact else "npb"
    page = 0
    while True:
        shown = labels[page * size : (page + 1) * size]
        say(f"\n{heading(title)} · page {page + 1}/{pages}")
        say(*shown if inspect else _numbered(shown))
        say(f"Navigation: {hint}n next; p previous; b back")
        typed = ask(prompt, 0 if inspect else len(shown), letters)
        if typed == BACK:
            return None
        if typed == "x":
            return len(labels)
        if typed.isdecimal():
            return page * size + int(typed) - 1
        page = min(max(page + (1 if typed == "n" else -1), 0), pages - 1)


def _numbered(labels: Sequence[str]) -> list[str]:
    return [f"{key(str(i))} {label}" for i, label in enumerate(labels, 1)]
