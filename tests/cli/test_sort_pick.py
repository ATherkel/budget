# Copyright 2026 Therkel
"""Picking a category at the sort prompt: by number, from a list or a search.

Every category has a number, its place in `taxonomy.toml` counted from 001,
so one number always means one category, in the list and in a search.
"""

import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from budget.profiles import load_profile_file
from tests.cli.commands import sort
from tests.cli.test_sort_command import (
    current_publication,
    export,
    published_household,
    rules_in,
    snapshot,
)

EXIT_OK = 0
EXIT_INTERRUPTED = 130
PROMPT = "[s] skip  [b] back  [h] keys  [q] quit, or a category ID: "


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

    def test_a_number_from_the_list_picks_that_category(self) -> None:
        for typed in ("2", "002"):
            with self.subTest(typed=typed):
                profile_file = published_household(
                    Path(self.enterContext(TemporaryDirectory())),
                    export(("01.03.2026", "Netto", -200)),
                )

                status, _, stderr = sort(profile_file, typed=f"{typed}\n1\n")

                assert (status, stderr) == (EXIT_OK, "")
                assert rules_in(load_profile_file(profile_file)) == [
                    {
                        "id": "r-sort-netto",
                        "when": {"description_contains": "Netto"},
                        "then": {"category": "household"},
                    }
                ]

    def test_a_number_no_category_has_says_so_and_asks_again(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )

        status, stdout, stderr = sort(profile_file, typed="3\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert lines[lines.index(f"{PROMPT}3") + 1 :][:2] == [
            "No category has number 3; ? lists them.",
            f"{PROMPT}q",
        ]

    def test_a_search_shows_the_matching_categories_by_their_list_numbers(
        self,
    ) -> None:
        # "/hold" matches Household alone; its number is its place in the
        # whole list, 002, not 1 for the first match.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )

        status, stdout, stderr = sort(profile_file, typed="/hold\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert lines[lines.index(f"{PROMPT}/hold") + 1 :][:2] == [
            "[002] Household (household)",
            f"{PROMPT}q",
        ]


class TransferAnswerTests(unittest.TestCase):
    def test_t_saves_a_transfer_claim_even_with_no_pair_yet(self) -> None:
        # One account, so the claim has nothing to pair with: it stays
        # unknown, and is saved all the same, to pair once the other side
        # is imported.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Overfoersel til opsparing", -500)),
        )

        status, stdout, stderr = sort(profile_file, typed="t\n1\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert 'Draft: text contains "Overfoersel til opsparing" -> a transfer' in (
            stdout.splitlines()
        )
        assert rules_in(load_profile_file(profile_file)) == [
            {
                "id": "r-sort-overfoersel-til-opsparing",
                "when": {"description_contains": "Overfoersel til opsparing"},
                "then": {"transfer_claim": True},
            }
        ]

    def test_a_group_claimed_as_a_transfer_is_not_asked_again(self) -> None:
        # The claim waits for its pair; asking again would only add a
        # second rule for the same texts.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Overfoersel til opsparing", -500)),
            rules=(
                '[[rule]]\nid = "r-opsparing"\n'
                'when.description_contains = "Overfoersel til opsparing"\n'
                "then.transfer_claim = true\n"
            ),
        )

        status, stdout, _ = sort(profile_file, typed="q\n")

        assert status == EXIT_OK
        assert stdout == "\nNo groups are left to sort.\n"


class NewCategoryTests(unittest.TestCase):
    def test_n_adds_a_category_and_files_the_group_under_it(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Baresso", -45)),
        )
        profile = load_profile_file(profile_file)

        status, stdout, stderr = sort(profile_file, typed="n\nCoffee\nfood\n1\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert (
            "Group for it (food, home, or a new group's ID), or b back: food" in lines
        )
        assert 'Draft: text contains "Baresso" -> coffee' in lines
        taxonomy = tomllib.loads(
            profile.input_file("taxonomy.toml").read_text(encoding="utf-8")
        )
        assert taxonomy["category"]["coffee"] == {"name": "Coffee", "group": "food"}
        assert rules_in(profile) == [
            {
                "id": "r-sort-baresso",
                "when": {"description_contains": "Baresso"},
                "then": {"category": "coffee"},
            }
        ]

    def test_ctrl_c_while_saving_a_new_category_puts_both_files_back(
        self,
    ) -> None:
        # Ctrl+C lands while Gold is being published, after taxonomy.toml
        # and rules.toml have both been written.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Baresso", -45)),
        )
        profile = load_profile_file(profile_file)
        inputs_before = snapshot(profile.inputs)
        publication_before = current_publication(profile)

        with mock.patch(
            "budget.sort_answers.rebuild_from_gold", side_effect=KeyboardInterrupt
        ):
            status, _, _ = sort(profile_file, typed="n\nCoffee\nfood\n1\n")

        assert status == EXIT_INTERRUPTED
        assert snapshot(profile.inputs) == inputs_before
        assert current_publication(profile) == publication_before
