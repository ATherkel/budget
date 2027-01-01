# Copyright 2026 Therkel
"""Run `budget` commands in-process, with an explicit, empty environment."""

import io
from collections.abc import Callable, Mapping
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import override
from unittest import mock

from budget.cli import main


def migrate(profile_file: Path, *options: str) -> tuple[int, str]:
    """Run `budget migrate` with one profile file; return status and stderr."""
    stderr = io.StringIO()
    with redirect_stderr(stderr):
        status = main(["--profile", str(profile_file), "migrate", *options], environ={})
    return status, stderr.getvalue()


def backup(profile_file: Path) -> tuple[int, str, str]:
    """Run `budget backup` with one profile file; return status and output."""
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        status = main(["--profile", str(profile_file), "backup"], environ={})
    return status, stdout.getvalue(), stderr.getvalue()


def restore(profile_file: Path, *options: str) -> tuple[int, str, str]:
    """Run `budget restore` with one profile file; return status and output."""
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        status = main(["--profile", str(profile_file), "restore", *options], environ={})
    return status, stdout.getvalue(), stderr.getvalue()


def dev_refresh(profile_file: Path, *options: str) -> tuple[int, str, str]:
    """Run `budget dev refresh` with one profile file; return status and output."""
    stdout = io.StringIO()
    stderr = io.StringIO()
    argv = ["--profile", str(profile_file), "dev", "refresh", *options]
    with redirect_stdout(stdout), redirect_stderr(stderr):
        status = main(argv, environ={})
    return status, stdout.getvalue(), stderr.getvalue()


def rebuild(profile_file: Path, *options: str) -> tuple[int, str, str]:
    """Run `budget rebuild` with one profile file; return status and output."""
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        status = main(["--profile", str(profile_file), "rebuild", *options], environ={})
    return status, stdout.getvalue(), stderr.getvalue()


class _ScriptedTerminal(io.StringIO):
    """Scripted answers that report themselves as typed at a terminal."""

    @override
    def isatty(self) -> bool:
        return True


def import_(
    profile_file: Path, *options: str, typed: str = "", terminal: bool = False
) -> tuple[int, str, str]:
    """Run `budget import` with one profile file; return status and output.

    `typed` is what the person types at the prompts, one answer per line, and
    `terminal` says whether a terminal is there to type them at.
    """
    answers: io.StringIO = _ScriptedTerminal(typed) if terminal else io.StringIO(typed)
    stdout = io.StringIO()
    stderr = io.StringIO()
    with (
        redirect_stdout(stdout),
        redirect_stderr(stderr),
        mock.patch("sys.stdin", answers),
    ):
        status = main(["--profile", str(profile_file), "import", *options], environ={})
    return status, stdout.getvalue(), stderr.getvalue()


# A typed line that stands for pressing Ctrl+C at that prompt.
CTRL_C = "^C\n"


class _EchoingTerminal(_ScriptedTerminal):
    """Scripted answers that a terminal echoes into the output as typed."""

    def __init__(
        self,
        typed: str,
        output: io.StringIO,
        meanwhile: Mapping[int, Callable[[], None]],
    ) -> None:
        super().__init__(typed)
        self._output = output
        self._meanwhile = meanwhile
        self._read = 0

    @override
    def readline(self, size: int = -1, /) -> str:
        line = super().readline(size)
        if line == CTRL_C:
            raise KeyboardInterrupt
        self._output.write(line)
        self._meanwhile.get(self._read, lambda: None)()
        self._read += 1
        return line


@dataclass(frozen=True)
class Shell:
    """Where `budget` runs: on a screen or into a pipe, and its environment."""

    screen: bool = False
    environ: Mapping[str, str] = field(default_factory=dict)


class _Output(io.StringIO):
    """Captured output that says whether it is a terminal screen."""

    def __init__(self, *, screen: bool) -> None:
        super().__init__()
        self._screen = screen

    @override
    def isatty(self) -> bool:
        return self._screen


def sort(
    profile_file: Path,
    *options: str,
    typed: str = "",
    terminal: bool = True,
    meanwhile: Mapping[int, Callable[[], None]] | None = None,
    shell: "Shell | None" = None,
) -> tuple[int, str, str]:
    """Run `budget sort` with one profile file; return status and output.

    `typed` is what the person types at the prompts, one answer per line, and
    `terminal` says whether a terminal is there to type them at. At a
    terminal each answer shows in the output after its prompt, as it does
    on screen. `meanwhile` maps an answer's position, from 0, to what
    another command does right after that answer is typed. `shell` says
    whether the output goes to a screen or a pipe, and with what
    environment `budget` runs; without it, a pipe and an empty one.
    """
    shell = shell or Shell()
    stdout = _Output(screen=shell.screen)
    answers = (
        _EchoingTerminal(typed, stdout, meanwhile or {})
        if terminal
        else io.StringIO(typed)
    )
    stderr = io.StringIO()
    argv = ["--profile", str(profile_file), "sort", *options]
    with (
        redirect_stdout(stdout),
        redirect_stderr(stderr),
        mock.patch("sys.stdin", answers),
    ):
        try:
            status = main(argv, environ=shell.environ)
        except KeyboardInterrupt:
            # Escaping, it would stop the whole test run instead of failing.
            message = "Ctrl+C escaped `budget sort` instead of ending it"
            raise AssertionError(message) from None
    return status, stdout.getvalue(), stderr.getvalue()


def set_passphrase(profile_file: Path, typed: str) -> tuple[int, str, str]:
    """Run `budget set-passphrase`; `typed` is the passphrase lines piped in."""
    stdout = io.StringIO()
    stderr = io.StringIO()
    with (
        redirect_stdout(stdout),
        redirect_stderr(stderr),
        mock.patch("sys.stdin", io.StringIO(typed)),
    ):
        status = main(["--profile", str(profile_file), "set-passphrase"], environ={})
    return status, stdout.getvalue(), stderr.getvalue()


def serve(profile_file: Path) -> tuple[int, str, str]:
    """Run `budget serve`, which a test only ever expects to refuse.

    Starting the server would block the test run, so it fails at once instead.
    """
    stdout = io.StringIO()
    stderr = io.StringIO()
    started = AssertionError("serve started a server instead of refusing")
    with (
        redirect_stdout(stdout),
        redirect_stderr(stderr),
        mock.patch("uvicorn.run", side_effect=started),
    ):
        status = main(["--profile", str(profile_file), "serve"], environ={})
    return status, stdout.getvalue(), stderr.getvalue()


def review(profile_file: Path, *options: str) -> tuple[int, str, str]:
    """Run `budget review` with one profile file; return status and output."""
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        status = main(["--profile", str(profile_file), "review", *options], environ={})
    return status, stdout.getvalue(), stderr.getvalue()


def suggest_rules(profile_file: Path, *options: str) -> tuple[int, str, str]:
    """Run `budget suggest-rules` with one profile file; return status and output."""
    stdout = io.StringIO()
    stderr = io.StringIO()
    argv = ["--profile", str(profile_file), "suggest-rules", *options]
    with redirect_stdout(stdout), redirect_stderr(stderr):
        status = main(argv, environ={})
    return status, stdout.getvalue(), stderr.getvalue()


def find_transaction(
    profile_file: Path, text: str, *options: str
) -> tuple[int, str, str]:
    """Run `budget find <text>` with one profile file; return status and output."""
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        status = main(
            ["--profile", str(profile_file), "find", text, *options], environ={}
        )
    return status, stdout.getvalue(), stderr.getvalue()


def check(profile_file: Path) -> tuple[int, str, str]:
    """Run `budget check` with one profile file; return status and output."""
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = main(["--profile", str(profile_file), "check"], environ={})
    return code, stdout.getvalue(), stderr.getvalue()


def status(profile_file: Path, *, now: datetime | None = None) -> tuple[int, str, str]:
    """Run `budget status` with one profile file; return status and output.

    `now` is the moment the command reads as the present, when a test needs one.
    """
    stdout = io.StringIO()
    stderr = io.StringIO()
    clock = mock.Mock(wraps=datetime)
    clock.now.return_value = datetime.now(UTC) if now is None else now
    with (
        redirect_stdout(stdout),
        redirect_stderr(stderr),
        mock.patch("budget.cli.datetime", clock),
    ):
        code = main(["--profile", str(profile_file), "status"], environ={})
    return code, stdout.getvalue(), stderr.getvalue()


def decide(profile_file: Path, *arguments: str) -> tuple[int, str, str]:
    """Run `budget decide` with one profile file; return status and output."""
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        status = main(
            ["--profile", str(profile_file), "decide", *arguments], environ={}
        )
    return status, stdout.getvalue(), stderr.getvalue()


def undo(profile_file: Path) -> tuple[int, str, str]:
    """Run `budget undo` with one profile file; return status and output."""
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        status = main(["--profile", str(profile_file), "undo"], environ={})
    return status, stdout.getvalue(), stderr.getvalue()
