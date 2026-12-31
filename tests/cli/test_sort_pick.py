# Copyright 2026 Therkel
"""Picking a category at the sort prompt: by number, from a list or a search.

Every category has a number, its place in `taxonomy.toml` counted from 001,
so one number always means one category, in the list and in a search.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.cli.commands import sort
from tests.cli.test_sort_command import export, published_household

EXIT_OK = 0
PROMPT = "[s] skip  [q] quit, or a category ID: "


class CategoryNumberTests(unittest.TestCase):
    def test_question_mark_lists_every_category_with_its_number(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )

        status, stdout, stderr = sort(profile_file, typed="?\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        listed = lines.index(f"{PROMPT}?") + 1
        assert lines[listed : listed + 2] == [
            "[001] Groceries (groceries)",
            "[002] Household (household)",
        ]
