# Copyright 2026 Therkel
"""Answering many groups at once: the suggestion list and transfer pairs.

Every line starts ticked. A number unticks or reticks it, `a` accepts what
is ticked with one save and one publish, and `b` leaves the list unsaved.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from budget.profiles import load_profile_file
from tests.cli.commands import check, sort
from tests.cli.test_sort_command import (
    current_publication,
    export,
    published_household,
    rules_in,
    snapshot,
)

EXIT_OK = 0
GROUP_PROMPT = "[s] skip  [b] back  [h] keys  [q] quit, or a category ID: "

# The household sorted one Netto and one Bilka before; the shops' other
# transactions are unknown, and their words point to those answers.
SORTED_BEFORE = """[[rule]]
id = "r-netto-city"
when.description_contains = "Netto City"
then.category = "groceries"

[[rule]]
id = "r-bilka-city"
when.description_contains = "Bilka City"
then.category = "household"
"""


def _household(folder: Path) -> Path:
    return published_household(
        folder,
        export(
            ("01.03.2026", "Netto City", -50),
            ("01.03.2026", "Bilka City", -40),
            ("02.03.2026", "Netto", -200),
            ("03.03.2026", "Bilka", -100),
        ),
        SORTED_BEFORE,
    )


class SuggestionListTests(unittest.TestCase):
    def test_accepting_the_list_saves_every_ticked_suggestion_in_one_publish(
        self,
    ) -> None:
        profile_file = _household(Path(self.enterContext(TemporaryDirectory())))
        before = current_publication(load_profile_file(profile_file))

        status, stdout, stderr = sort(profile_file, typed="l\na\n1\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        listed = lines.index(f"{GROUP_PROMPT}l")
        assert lines[listed + 1 : listed + 4] == [
            "Suggestions, best first:",
            "  [x] 1  Netto -> Groceries (100%, 1 tx)",
            "  [x] 2  Bilka -> Household (100%, 1 tx)",
        ]
        assert "No groups are left to sort." in lines
        profile = load_profile_file(profile_file)
        assert [rule["then"] for rule in rules_in(profile)[2:]] == [
            {"category": "groceries"},
            {"category": "household"},
        ]
        assert current_publication(profile) == before + 1

    def test_an_unticked_suggestion_is_left_alone_and_asked_after(self) -> None:
        profile_file = _household(Path(self.enterContext(TemporaryDirectory())))

        status, stdout, stderr = sort(profile_file, typed="l\n1\na\n1\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        unticked = lines.index("Number to tick or untick, [a] accept  [b] back: 1")
        assert lines[unticked + 2 : unticked + 4] == [
            "  [ ] 1  Netto -> Groceries (100%, 1 tx)",
            "  [x] 2  Bilka -> Household (100%, 1 tx)",
        ]
        assert "Group 1 of 1: Netto" in lines
        profile = load_profile_file(profile_file)
        assert [rule["then"] for rule in rules_in(profile)[2:]] == [
            {"category": "household"}
        ]

    def test_b_from_the_list_writes_nothing(self) -> None:
        folder = Path(self.enterContext(TemporaryDirectory()))
        profile_file = _household(folder)
        before = snapshot(folder)

        status, stdout, stderr = sort(profile_file, typed="l\nb\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        back = lines.index("Number to tick or untick, [a] accept  [b] back: b")
        assert lines[back + 1 : back + 3] == ["", "Group 1 of 2: Netto"]
        assert snapshot(folder) == before


class TransferPairTests(unittest.TestCase):
    def test_accepting_the_pairs_claims_both_sides_of_each_as_a_transfer(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("02.03.2026", "Til opsparing", -500)),
            savings=export(("02.03.2026", "Fra budgetkonto", 500)),
        )
        before = current_publication(load_profile_file(profile_file))

        status, stdout, stderr = sort(profile_file, typed="p\na\n1\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        listed = lines.index(f"{GROUP_PROMPT}p")
        assert lines[listed + 1 : listed + 3] == [
            "Transfer pairs, same day and amount:",
            (
                '  [x] 1  02-03-2026  500.00 DKK  Joint current "Til opsparing" -> '
                'Joint savings "Fra budgetkonto"'
            ),
        ]
        assert "No groups are left to sort." in lines
        profile = load_profile_file(profile_file)
        assert rules_in(profile) == [
            {
                "id": "r-sort-til-opsparing",
                "when": {"description_contains": "Til opsparing"},
                "then": {"transfer_claim": True},
            },
            {
                "id": "r-sort-fra-budgetkonto",
                "when": {"description_contains": "Fra budgetkonto"},
                "then": {"transfer_claim": True},
            },
        ]
        assert current_publication(profile) == before + 1

    def test_an_unticked_pair_is_left_alone_and_asked_after(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("02.03.2026", "Til opsparing", -500), ("03.03.2026", "Husleje", -90)
            ),
            savings=export(("02.03.2026", "Fra budgetkonto", 500)),
        )
        before = rules_in(load_profile_file(profile_file))

        status, stdout, stderr = sort(profile_file, typed="p\n1\na\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert "Group 1 of 3: Til opsparing" in stdout.splitlines()
        assert rules_in(load_profile_file(profile_file)) == before


class AcceptedListCheckTests(unittest.TestCase):
    def test_accepting_the_list_leaves_only_unsuggested_groups_and_check_passes(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Netto City", -50),
                ("02.03.2026", "Netto", -200),
                ("03.03.2026", "Tandlaege Hansen", -700, "Sundhed", "Tandlaege"),
            ),
            SORTED_BEFORE,
        )

        status, stdout, stderr = sort(profile_file, typed="l\na\n1\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert "Group 1 of 1: Tandlaege Hansen" in stdout.splitlines()
        assert check(profile_file)[0] == EXIT_OK


class GroupSuggestionTests(unittest.TestCase):
    def test_a_group_shows_its_suggestion_and_enter_takes_it(self) -> None:
        profile_file = _household(Path(self.enterContext(TemporaryDirectory())))

        status, stdout, stderr = sort(profile_file, typed="\n1\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert lines[lines.index(f"{GROUP_PROMPT}") - 1] == (
            "  Suggestion: Groceries (100% agree); Enter takes it"
        )
        assert rules_in(load_profile_file(profile_file))[2] == {
            "id": "r-sort-netto",
            "when": {"description_contains": "Netto"},
            "then": {"category": "groceries"},
        }
