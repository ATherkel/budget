# Copyright 2026 Therkel
"""Run `budget` commands in-process, with an explicit, empty environment."""

import io
from collections.abc import Callable, Mapping
from contextlib import redirect_stderr, redirect_stdout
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

    def __init__(self, typed: str, each_line: Callable[[], None] | None = None) -> None:
        """Hold the answers; `each_line` runs as each one is typed."""
        super().__init__(typed)
        self._each_line = each_line

    @override
    def isatty(self) -> bool:
        return True

    @override
    def readline(self, size: int = -1, /) -> str:
        if self._each_line is not None:
            self._each_line()
        return super().readline(size)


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


class _Terminal(io.StringIO):
    """Captured output that says it is a terminal, as a person's console does."""

    @override
    def isatty(self) -> bool:
        """Say this output is a terminal."""
        return True


def sort(
    profile_file: Path,
    typed: str,
    *,
    each_line: Callable[[], None] | None = None,
    environ: Mapping[str, str] | None = None,
    terminal: bool = False,
) -> tuple[int, str, str]:
    """Run `budget sort`; `typed` is the person's answers, one per line.

    `each_line` runs as each answer is typed, while the command waits for it.
    `terminal` makes the output say it is a terminal, as a console does.
    """
    stdout = _Terminal() if terminal else io.StringIO()
    stderr = io.StringIO()
    with (
        redirect_stdout(stdout),
        redirect_stderr(stderr),
        mock.patch("sys.stdin", _ScriptedTerminal(typed, each_line)),
    ):
        status = main(
            ["--profile", str(profile_file), "sort"], environ=environ or {}
        )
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
