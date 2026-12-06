# Copyright 2026 Therkel
"""Ctrl+C stops any `budget` command in one line, without a traceback.

The seam is the CLI itself. Ctrl+C is pressed by raising `KeyboardInterrupt`
where the command is working, as Python does when the operator presses it.
"""

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import pytest

from budget.cli import main
from tests.cli.commands import check
from tests.cli.pipelines import write_inputs
from tests.cli.profile_files import development_profile, write_profile

# The shell's own status for a command stopped by Ctrl+C: 128 + SIGINT.
EXIT_INTERRUPTED = 130


class InterruptTests(unittest.TestCase):
    def test_ctrl_c_in_any_command_stops_it_in_one_line(self) -> None:
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            profile_file = write_profile(folder)
            write_inputs(development_profile(folder))

            with mock.patch("budget.checking.check", side_effect=KeyboardInterrupt):
                try:
                    status, _, stderr = check(profile_file)
                except KeyboardInterrupt:
                    escaped = "Ctrl+C escaped budget check as a traceback"
                    raise AssertionError(escaped) from None

            assert (status, stderr) == (EXIT_INTERRUPTED, "budget: stopped.\n")

    def test_budget_debug_lets_ctrl_c_show_its_traceback(self) -> None:
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            profile_file = write_profile(folder)
            write_inputs(development_profile(folder))
            argv = ["--profile", str(profile_file), "check"]

            with (
                mock.patch("budget.checking.check", side_effect=KeyboardInterrupt),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
                pytest.raises(KeyboardInterrupt),
            ):
                main(argv, environ={"BUDGET_DEBUG": "1"})
