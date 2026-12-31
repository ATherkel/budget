# Copyright 2026 Therkel
"""Line-oriented input and output."""

import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar

_COLOR = ContextVar("sort_color", default=False)

if sys.platform == "win32":
    import ctypes
    import msvcrt

    @contextmanager
    def windows_console() -> Iterator[bool]:
        """Enable virtual terminal output for this session only."""
        api = ctypes.windll.kernel32
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdout.fileno()))
        mode = ctypes.c_ulong()
        enabled = bool(
            api.GetConsoleMode(handle, ctypes.byref(mode))
            and api.SetConsoleMode(handle, mode.value | 4)
        )
        try:
            yield enabled
        finally:
            if enabled:
                api.SetConsoleMode(handle, mode.value)


@contextmanager
def colors(environ: Mapping[str, str]) -> Iterator[None]:
    """Respect explicit preferences even when output is redirected."""
    tty = sys.stdout.isatty()
    enabled = not environ.get("NO_COLOR") and bool(
        environ.get("FORCE_COLOR") or (tty and environ.get("TERM") != "dumb")
    )
    token = _COLOR.set(enabled)
    try:
        if enabled and tty and sys.platform == "win32":
            with windows_console() as supported:
                _COLOR.set(supported)
                yield
        else:
            yield
    finally:
        _COLOR.reset(token)


def style(text: str, code: int) -> str:
    """Style only operator-facing text."""
    return f"\x1b[{code}m{text}\x1b[0m" if _COLOR.get() else text


def say(text: str) -> None:
    """Write one terminal line."""
    sys.stdout.write(text + "\n")


def ask(prompt: str) -> str:
    """Read an answer without changing its case."""
    sys.stdout.write(style(prompt, 33) + " > ")
    sys.stdout.flush()
    line = str(sys.stdin.readline())
    if not line or line.strip().casefold() == "q":
        raise EOFError
    return line.strip()


def pages(lines: list[str]) -> None:
    """Inspect every row without changing the answer."""
    start = 0
    while True:
        for line in lines[start : start + 10]:
            say(line)
        if ask("Enter next, b back").casefold() == "b" or start + 10 >= len(lines):
            return
        start += 10
