# Copyright 2026 Therkel
"""Answers saved as "not sure": sorted and counted, but findable to check later.

A rule with `unsure = true` classifies as any other rule does. The mark is
the household's note on the rule, read from `rules.toml`.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.cli.commands import check, sort
from tests.cli.test_sort_command import export, published_household

EXIT_OK = 0
NETTO_UNSURE = (
    '[[rule]]\nid = "r-netto"\nunsure = true\n'
    'when.description_contains = "Netto"\nthen.category = "groceries"\n'
)


class UnsureRuleTests(unittest.TestCase):
    def test_an_unsure_rule_sorts_as_any_other_rule_does(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
            rules=NETTO_UNSURE,
        )

        status, stdout, _ = sort(profile_file, typed="q\n")

        assert (status, check(profile_file)[0]) == (EXIT_OK, EXIT_OK)
        assert stdout == "\nNo groups are left to sort.\n"
