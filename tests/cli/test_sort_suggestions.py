# Copyright 2026 Therkel
"""`budget sort --suggestions`: how many unknowns the household's answers cover.

It prints counts only, so the owner can see on real data how much a ticked
list would sort before that list exists. A suggestion comes from plain
counting over the transactions already sorted: the share of past matches
that agree is its confidence.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.cli.commands import sort
from tests.cli.test_sort_command import export, published_household

EXIT_OK = 0


class SuggestionCountTests(unittest.TestCase):
    def test_with_nothing_sorted_yet_every_unknown_has_no_suggestion(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Café", -45)),
        )

        status, stdout, stderr = sort(profile_file, "--suggestions", terminal=False)

        assert (status, stderr) == (EXIT_OK, "")
        assert stdout == (
            "2 unknown transactions, 245.00 DKK out, 0.00 DKK in\n"
            "  Suggested, 90% or more agree: 0 transactions, "
            "0.00 DKK out, 0.00 DKK in\n"
            "  Suggested, 70% to 89% agree: 0 transactions, "
            "0.00 DKK out, 0.00 DKK in\n"
            "  Suggested, under 70% agree: 0 transactions, "
            "0.00 DKK out, 0.00 DKK in\n"
            "  No suggestion: 2 transactions, 245.00 DKK out, 0.00 DKK in\n"
        )
