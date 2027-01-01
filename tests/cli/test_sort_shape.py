# Copyright 2026 Therkel
"""Shaping an answer's rule before it is saved: its text, account and money.

Every field starts at what sort would write by itself. Each one the owner
sets shows as chosen or changed, so the draft says what came from whom.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from budget.profiles import load_profile_file
from tests.cli.commands import sort
from tests.cli.test_sort_command import export, published_household, rules_in

EXIT_OK = 0
SAVE_MENU = (
    "[1] Save  [2] Cancel  [3] Not sure  [4] Text  [5] Account  "
    "[6] Money in/out  [7] Priority  [8] Every change  [b] back: "
)


class TextMatchTests(unittest.TestCase):
    def test_the_text_can_match_as_the_start_of_the_description(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )

        status, stdout, stderr = sort(profile_file, typed="groceries\n4\n2\nNet\n1\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert f"{SAVE_MENU}4" in stdout.splitlines()
        assert rules_in(load_profile_file(profile_file)) == [
            {
                "id": "r-sort-netto",
                "when": {"description_starts_with": "Net"},
                "then": {"category": "groceries"},
            }
        ]

    def test_each_field_says_whether_it_is_the_default_or_changed(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )

        status, stdout, stderr = sort(
            profile_file, typed="groceries\n4\n2\nNet\n2\nq\n"
        )

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        edit = lines.index(f"{SAVE_MENU}4")
        assert lines[edit - 6 : edit - 1] == [
            'Draft: text contains "Netto" -> groceries',
            '  Text: contains "Netto"  [default]',
            "  Account: any  [default]",
            "  Money: in and out  [default]",
            "  Priority: 0  [default]",
        ]
        assert lines[edit + 4 : edit + 9] == [
            'Draft: text starts with "Net" -> groceries',
            '  Text: starts with "Net"  [changed; was contains "Netto"]',
            "  Account: any  [default]",
            "  Money: in and out  [default]",
            "  Priority: 0  [default]",
        ]

    def test_the_text_can_match_the_whole_description_exactly(self) -> None:
        # Exact is a regex anchored at both ends, the owner's text escaped,
        # so the brackets match as brackets.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto (Aarhus)", -200)),
        )

        status, stdout, stderr = sort(
            profile_file, typed="groceries\n4\n3\nNetto (Aarhus)\n1\n"
        )

        assert (status, stderr) == (EXIT_OK, "")
        assert 'Draft: text is exactly "Netto (Aarhus)" -> groceries' in (
            stdout.splitlines()
        )
        assert rules_in(load_profile_file(profile_file))[0]["when"] == {
            "description_regex": r"^Netto\ \(Aarhus\)$"
        }

    def test_the_text_can_be_the_owners_own_regex(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )

        status, stdout, stderr = sort(profile_file, typed="groceries\n4\n4\nnet+o\n1\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert 'Draft: text matches regex "net+o" -> groceries' in lines
        assert rules_in(load_profile_file(profile_file))[0]["when"] == {
            "description_regex": "net+o"
        }

    def test_an_invalid_regex_is_explained_and_the_draft_keeps_its_text(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )

        status, stdout, stderr = sort(profile_file, typed="groceries\n4\n4\n(\n1\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        # The reason in brackets is Python's own wording, so only its frame
        # is pinned.
        refusal = lines[lines.index("Text, or b back: (") + 1]
        assert refusal.startswith("That regex is not valid (")
        assert refusal.endswith("), so the draft keeps its text.")
        assert rules_in(load_profile_file(profile_file))[0]["when"] == {
            "description_contains": "Netto"
        }


class FilterTests(unittest.TestCase):
    def test_an_account_narrows_the_rule_and_shows_as_chosen(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )

        status, stdout, stderr = sort(
            profile_file, typed="groceries\n5\njoint-current\n1\n"
        )

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert (
            "Account (joint-current, joint-savings, or any), or b back: joint-current"
            in lines
        )
        assert "  Account: joint-current  [chosen]" in lines
        assert rules_in(load_profile_file(profile_file))[0]["when"] == {
            "account": "joint-current",
            "description_contains": "Netto",
        }

    def test_money_out_only_narrows_the_rule_and_shows_as_chosen(self) -> None:
        # The refund of 50 stays unknown: the rule covers money out only.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Netto", 50)),
        )

        status, stdout, stderr = sort(profile_file, typed="groceries\n6\n2\n1\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert "Money [1] in and out  [2] out only  [3] in only, or b back: 2" in lines
        assert "  Money: out only  [chosen]" in lines
        assert "  Sorts 1 of the group's 2 transactions" in lines
        assert rules_in(load_profile_file(profile_file))[0]["when"] == {
            "description_contains": "Netto",
            "amount_sign": "negative",
        }

    def test_what_a_narrowed_rule_leaves_of_its_group_is_asked_next(self) -> None:
        # Bilka has more money out than Netto's refund, so biggest first
        # would ask Bilka next; the refund left of Netto comes first.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Netto", -200),
                ("02.03.2026", "Netto", 5),
                ("03.03.2026", "Bilka", -100),
            ),
        )

        status, stdout, stderr = sort(profile_file, typed="groceries\n6\n2\n1\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        headings = [line for line in stdout.splitlines() if line.startswith("Group ")]
        assert headings[1] == "Group 1 of 2: Netto"

    def test_b_at_each_field_question_keeps_the_draft_as_it_was(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )

        status, _, stderr = sort(
            profile_file, typed="groceries\n4\nb\n4\n2\nb\n5\nb\n6\nb\n1\n"
        )

        assert (status, stderr) == (EXIT_OK, "")
        assert rules_in(load_profile_file(profile_file))[0]["when"] == {
            "description_contains": "Netto"
        }


class PriorityTests(unittest.TestCase):
    def test_a_chosen_priority_number_is_saved_and_shows_as_chosen(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )

        status, stdout, stderr = sort(profile_file, typed="groceries\n7\n5\n1\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert "  Priority: 5  [chosen]" in stdout.splitlines()
        assert rules_in(load_profile_file(profile_file)) == [
            {
                "id": "r-sort-netto",
                "priority": 5,
                "when": {"description_contains": "Netto"},
                "then": {"category": "groceries"},
            }
        ]

    def test_priority_lists_the_rules_the_transactions_match_and_goes_above_one(
        self,
    ) -> None:
        # The refund is sorted by its own rule at priority 2. Going above that
        # rule moves the refund to groceries too; the draft says so first.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Netto", 5)),
            REFUND_RULE,
        )

        status, stdout, stderr = sort(
            profile_file, typed="groceries\n7\nabove r-netto-refund\n1\ny\n"
        )

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        asked = lines.index(f"{SAVE_MENU}7")
        assert lines[asked + 1 : asked + 3] == [
            "Rules these transactions match:",
            (
                '  r-netto-refund  priority 2  text contains "Netto", '
                "money in only -> household"
            ),
        ]
        assert "  Priority: 3  [chosen]" in lines
        assert rules_in(load_profile_file(profile_file))[1]["priority"] == 3

    def test_priority_can_go_below_a_rule_so_that_rule_keeps_its_transactions(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Netto", 5)),
            REFUND_RULE,
        )

        status, stdout, stderr = sort(
            profile_file, typed="groceries\n7\nbelow r-netto-refund\n1\n"
        )

        assert (status, stderr) == (EXIT_OK, "")
        assert "  Priority: 1  [chosen]" in stdout.splitlines()
        assert rules_in(load_profile_file(profile_file))[1]["priority"] == 1


REFUND_RULE = """[[rule]]
id = "r-netto-refund"
priority = 2
when.description_contains = "Netto"
when.amount_sign = "positive"
then.category = "household"
"""


class ChangeCardTests(unittest.TestCase):
    def test_a_change_to_a_sorted_transaction_shows_as_a_card_without_ids(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Netto", 5)),
            REFUND_RULE,
        )

        status, stdout, stderr = sort(profile_file, typed="groceries\n7\n3\n2\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        shown = lines.index("  Also changes 1 sorted transaction:")
        assert lines[shown + 1 : shown + 4] == [
            "    02-03-2026  Joint current  5.00 DKK",
            "    Netto",
            "    Now: Household  After: Groceries",
        ]

    def test_every_change_lists_each_one_with_the_rules_that_sort_it(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Netto", 5)),
            REFUND_RULE,
        )

        status, stdout, stderr = sort(profile_file, typed="groceries\n7\n3\n8\n2\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        listed = lines.index(f"{SAVE_MENU}8")
        assert lines[listed + 1] == (
            "  02-03-2026  joint-current  5.00 DKK  Netto  "
            "household (r-netto-refund) -> groceries (r-sort-netto)"
        )
