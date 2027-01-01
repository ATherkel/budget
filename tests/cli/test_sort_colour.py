# Copyright 2026 Therkel
"""Colour in `budget sort`: what stands out on a screen, and when it is off.

A screen gets colour; a pipe, a file or `TERM=dumb` gets plain text.
`FORCE_COLOR` turns it on anywhere, and a non-empty `NO_COLOR` always
turns it off.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.cli.commands import Shell, sort
from tests.cli.test_sort_command import export, published_household

EXIT_OK = 0
BOLD = "\x1b[1m"
RESET = "\x1b[0m"
SCREEN = Shell(screen=True)
GREEN = "\x1b[32m"
RED = "\x1b[31m"
YELLOW = "\x1b[33m"
SORTED_BEFORE = """[[rule]]
id = "r-netto-city"
when.description_contains = "Netto City"
then.category = "groceries"
"""


def _household(folder: Path) -> Path:
    return published_household(folder, export(("01.03.2026", "Netto", -200)))


class ScreenTests(unittest.TestCase):
    def test_a_screen_shows_the_group_heading_in_bold(self) -> None:
        profile_file = _household(Path(self.enterContext(TemporaryDirectory())))

        status, stdout, stderr = sort(profile_file, typed="q\n", shell=SCREEN)

        assert (status, stderr) == (EXIT_OK, "")
        assert f"{BOLD}Group 1 of 1: Netto{RESET}" in stdout.splitlines()

    def test_the_suggestion_is_green(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto City", -50), ("02.03.2026", "Netto", -200)),
            SORTED_BEFORE,
        )

        status, stdout, stderr = sort(profile_file, typed="q\n", shell=SCREEN)

        assert (status, stderr) == (EXIT_OK, "")
        assert (
            f"  Suggestion: {GREEN}Groceries (100% agree){RESET}; Enter takes it"
            in stdout.splitlines()
        )

    def test_money_out_is_red_and_money_in_green_in_the_examples(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Netto", 5)),
        )

        status, stdout, stderr = sort(profile_file, typed="q\n", shell=SCREEN)

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert f"    02-03-2026  joint-current  {GREEN}5.00 DKK{RESET}  Netto" in lines
        assert f"    01-03-2026  joint-current  {RED}-200.00 DKK{RESET}  Netto" in lines

    def test_the_keys_to_type_are_yellow_and_markers_stay_plain(self) -> None:
        profile_file = _household(Path(self.enterContext(TemporaryDirectory())))

        status, stdout, stderr = sort(
            profile_file, typed="groceries\n2\nq\n", shell=SCREEN
        )

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert (
            f"{YELLOW}[s]{RESET} skip  {YELLOW}[b]{RESET} back  "
            f"{YELLOW}[h]{RESET} keys  "
            f"{YELLOW}[q]{RESET} quit, or a category ID: groceries"
        ) in lines
        assert any(line.startswith(f"{YELLOW}[1]{RESET} Save  ") for line in lines)
        assert '  Text: contains "Netto"  [default]' in lines

    def test_a_draft_and_a_list_open_with_a_bold_heading(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto City", -50), ("02.03.2026", "Netto", -200)),
            SORTED_BEFORE,
        )

        status, stdout, stderr = sort(
            profile_file, typed="groceries\n2\nl\nb\nq\n", shell=SCREEN
        )

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert f'{BOLD}Draft: text contains "Netto" -> groceries{RESET}' in lines
        assert f"{BOLD}Suggestions, best first:{RESET}" in lines


class PlainTextTests(unittest.TestCase):
    def test_a_pipe_gets_plain_text(self) -> None:
        profile_file = _household(Path(self.enterContext(TemporaryDirectory())))

        status, stdout, stderr = sort(profile_file, typed="q\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert "\x1b[" not in stdout

    def test_a_dumb_terminal_gets_plain_text(self) -> None:
        profile_file = _household(Path(self.enterContext(TemporaryDirectory())))

        status, stdout, stderr = sort(
            profile_file,
            typed="q\n",
            shell=Shell(screen=True, environ={"TERM": "dumb"}),
        )

        assert (status, stderr) == (EXIT_OK, "")
        assert "Group 1 of 1: Netto" in stdout.splitlines()


class EnvironmentTests(unittest.TestCase):
    def test_force_color_turns_colour_on_in_a_pipe(self) -> None:
        profile_file = _household(Path(self.enterContext(TemporaryDirectory())))

        status, stdout, stderr = sort(
            profile_file, typed="q\n", shell=Shell(environ={"FORCE_COLOR": "1"})
        )

        assert (status, stderr) == (EXIT_OK, "")
        assert f"{BOLD}Group 1 of 1: Netto{RESET}" in stdout.splitlines()

    def test_no_color_turns_colour_off_even_with_force_color(self) -> None:
        profile_file = _household(Path(self.enterContext(TemporaryDirectory())))

        status, stdout, stderr = sort(
            profile_file,
            typed="q\n",
            shell=Shell(screen=True, environ={"NO_COLOR": "1", "FORCE_COLOR": "1"}),
        )

        assert (status, stderr) == (EXIT_OK, "")
        assert "Group 1 of 1: Netto" in stdout.splitlines()


class KeyListTests(unittest.TestCase):
    def test_the_keys_h_lists_are_yellow_too(self) -> None:
        profile_file = _household(Path(self.enterContext(TemporaryDirectory())))

        status, stdout, stderr = sort(profile_file, typed="h\nq\n", shell=SCREEN)

        assert (status, stderr) == (EXIT_OK, "")
        assert (
            f"  {YELLOW}[?]{RESET} list categories  {YELLOW}[/text]{RESET} find one  "
            f"{YELLOW}[001]{RESET} pick by number"
        ) in stdout.splitlines()
