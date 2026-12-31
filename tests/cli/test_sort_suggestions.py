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

from budget.profiles import load_profile_file
from tests.cli.commands import sort
from tests.cli.test_sort_command import (
    current_publication,
    export,
    published_household,
    snapshot,
)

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

    def test_a_word_shared_with_sorted_transactions_suggests_their_category(
        self,
    ) -> None:
        # Both sorted "Netto Aarhus" transactions are groceries, so the word
        # "Netto" points to groceries with every past match agreeing. The
        # café shares no word, and no bank label, with anything sorted.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Netto Aarhus", -100),
                ("02.03.2026", "Netto Aarhus", -50),
                ("03.03.2026", "Netto Vesterbro", -80),
                ("04.03.2026", "Café", -45, "Fritid", "Café"),
            ),
            rules=(
                '[[rule]]\nid = "r-aarhus"\n'
                'when.description_contains = "Netto Aarhus"\n'
                'then.category = "groceries"\n'
            ),
        )

        status, stdout, stderr = sort(profile_file, "--suggestions", terminal=False)

        assert (status, stderr) == (EXIT_OK, "")
        assert stdout.splitlines()[1:2] + stdout.splitlines()[4:] == [
            "  Suggested, 90% or more agree: 1 transaction, 80.00 DKK out, 0.00 DKK in",
            "  No suggestion: 1 transaction, 45.00 DKK out, 0.00 DKK in",
        ]

    def test_the_share_of_past_matches_that_agree_sets_the_tier(self) -> None:
        # "Netto" was sorted three times as groceries and once as household:
        # 3 of 4 agree, 75%.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Netto Aarhus", -100),
                ("01.03.2026", "Netto Aarhus", -50),
                ("02.03.2026", "Netto Aarhus", -60),
                ("02.03.2026", "Netto Køge", -30),
                ("03.03.2026", "Netto Vesterbro", -80),
            ),
            rules=(
                '[[rule]]\nid = "r-aarhus"\n'
                'when.description_contains = "Netto Aarhus"\n'
                'then.category = "groceries"\n\n'
                '[[rule]]\nid = "r-koge"\n'
                'when.description_contains = "Netto Køge"\n'
                'then.category = "household"\n'
            ),
        )

        status, stdout, stderr = sort(profile_file, "--suggestions", terminal=False)

        assert (status, stderr) == (EXIT_OK, "")
        assert stdout.splitlines()[1:3] == [
            "  Suggested, 90% or more agree: 0 transactions, 0.00 DKK out, 0.00 DKK in",
            "  Suggested, 70% to 89% agree: 1 transaction, 80.00 DKK out, 0.00 DKK in",
        ]

    def test_bank_labels_shared_with_sorted_transactions_suggest_when_no_word_does(
        self,
    ) -> None:
        # Føtex shares no word with Irma, but the bank labels both "Mad",
        # "Dagligvarer", and Irma is sorted as groceries.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Irma", -100),
                ("02.03.2026", "Føtex", -70),
                ("03.03.2026", "Café", -45, "Fritid", "Café"),
            ),
            rules=(
                '[[rule]]\nid = "r-irma"\n'
                'when.description_contains = "Irma"\nthen.category = "groceries"\n'
            ),
        )

        status, stdout, stderr = sort(profile_file, "--suggestions", terminal=False)

        assert (status, stderr) == (EXIT_OK, "")
        assert stdout.splitlines()[1:2] + stdout.splitlines()[4:] == [
            "  Suggested, 90% or more agree: 1 transaction, 70.00 DKK out, 0.00 DKK in",
            "  No suggestion: 1 transaction, 45.00 DKK out, 0.00 DKK in",
        ]

    def test_transactions_without_bank_labels_suggest_nothing_to_each_other(
        self,
    ) -> None:
        # Neither row has a bank label, so having none is not a likeness.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Irma", -100, "", ""),
                ("02.03.2026", "Føtex", -70, "", ""),
            ),
            rules=(
                '[[rule]]\nid = "r-irma"\n'
                'when.description_contains = "Irma"\nthen.category = "groceries"\n'
            ),
        )

        status, stdout, stderr = sort(profile_file, "--suggestions", terminal=False)

        assert (status, stderr) == (EXIT_OK, "")
        assert stdout.splitlines()[4:] == [
            "  No suggestion: 1 transaction, 70.00 DKK out, 0.00 DKK in",
        ]

    def test_counting_suggestions_writes_nothing(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto Aarhus", -100), ("02.03.2026", "Netto", -80)),
            rules=(
                '[[rule]]\nid = "r-aarhus"\n'
                'when.description_contains = "Aarhus"\nthen.category = "groceries"\n'
            ),
        )
        profile = load_profile_file(profile_file)
        inputs_before = snapshot(profile.inputs)
        publication_before = current_publication(profile)

        status, _, stderr = sort(profile_file, "--suggestions", terminal=False)

        assert (status, stderr) == (EXIT_OK, "")
        assert snapshot(profile.inputs) == inputs_before
        assert current_publication(profile) == publication_before
