# Copyright 2026 Therkel
"""How `sort` colours what it says: only when colour is asked for."""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Final

# The terminal's escape codes (ECMA-48).
BOLD: Final = "\x1b[1m"
_RESET: Final = "\x1b[0m"

_ON: Final[ContextVar[bool]] = ContextVar("colour", default=False)


def wanted(environ: Mapping[str, str]) -> bool:
    """Say whether the environment asks for colour.

    A non-empty `NO_COLOR` (no-color.org) refuses it, whatever else asks.
    """
    if environ.get("NO_COLOR"):
        return False
    return bool(environ.get("FORCE_COLOR"))


@contextmanager
def colouring(*, on: bool) -> Iterator[None]:
    """Colour what is painted inside, or leave it plain."""
    token = _ON.set(on)
    try:
        yield
    finally:
        _ON.reset(token)


def paint(style: str, text: str) -> str:
    """Return the text in the style when colouring, else as it is."""
    return f"{style}{text}{_RESET}" if _ON.get() else text
