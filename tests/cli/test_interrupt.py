# Copyright 2026 Therkel
"""Ctrl+C in any `budget` command: one line and exit 130, not a traceback.

Ctrl+C reaches Python as `KeyboardInterrupt` from whatever was reading the
keyboard, so the tests raise it from standard input.
"""

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import override
from unittest import mock

import pytest

from budget.cli import main
from budget.gold.storage import migrate_gold
from budget.profiles import load_profile_file
from tests.cli.profile_files import write_dashboard_profile

EXIT_INTERRUPTED = 130


class _PressedCtrlC(io.StringIO):
    """Standard input at which the person presses Ctrl+C."""

    @override
    def readline(self, size: int = -1, /) -> str:
        raise KeyboardInterrupt


def interrupted(argv: list[str], environ: dict[str, str]) -> tuple[int, str]:
    """Run `main` with Ctrl+C pressed at its first read; return status, stderr."""
    stderr = io.StringIO()
    with (
        redirect_stdout(io.StringIO()),
        redirect_stderr(stderr),
        mock.patch("sys.stdin", _PressedCtrlC()),
    ):
        try:
            status = main(argv, environ=environ)
        except KeyboardInterrupt:
            message = "Ctrl+C escaped `budget` instead of ending it"
            raise AssertionError(message) from None
    return status, stderr.getvalue()


class InterruptTests(unittest.TestCase):
    def test_ctrl_c_in_another_command_stops_with_one_line(self) -> None:
        folder = Path(self.enterContext(TemporaryDirectory()))
        profile_file = write_dashboard_profile(folder)
        migrate_gold(load_profile_file(profile_file))

        status, stderr = interrupted(
            ["--profile", str(profile_file), "set-passphrase"], environ={}
        )

        assert (status, stderr) == (EXIT_INTERRUPTED, "budget: stopped by Ctrl+C\n")

    def test_with_budget_debug_set_ctrl_c_shows_its_traceback(self) -> None:
        # Python prints the traceback of an interrupt that leaves `main`.
        folder = Path(self.enterContext(TemporaryDirectory()))
        profile_file = write_dashboard_profile(folder)
        migrate_gold(load_profile_file(profile_file))
        argv = ["--profile", str(profile_file), "set-passphrase"]

        with (
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
            mock.patch("sys.stdin", _PressedCtrlC()),
            pytest.raises(KeyboardInterrupt),
        ):
            main(argv, environ={"BUDGET_DEBUG": "1"})
