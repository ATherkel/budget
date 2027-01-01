# Copyright 2026 Therkel
"""Answers saved as "not sure": sorted and counted, but findable to check later.

A rule with `unsure = true` classifies as any other rule does. The mark is
the household's note on the rule, read from `rules.toml`.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from budget.profiles import load_profile_file
from tests.cli.commands import check, sort, status
from tests.cli.imports import clean_checkout
from tests.cli.test_sort_command import (
    current_publication,
    export,
    published_household,
    rules_in,
)

EXIT_OK = 0
EXIT_REFUSED_ENVIRONMENT = 4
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

    def test_an_answer_saved_as_not_sure_writes_an_unsure_rule(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )
        profile = load_profile_file(profile_file)

        status, stdout, stderr = sort(profile_file, typed="groceries\n3\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert (
            "[1] Save  [2] Cancel  [3] Not sure  [4] Text  [5] Account  "
            "[6] Money in/out  [7] Priority  [8] Every change  [b] back: 3"
        ) in stdout.splitlines()
        assert rules_in(profile) == [
            {
                "id": "r-sort-netto",
                "unsure": True,
                "when": {"description_contains": "Netto"},
                "then": {"category": "groceries"},
            }
        ]

    def test_progress_counts_unsure_as_sorted_and_shows_its_share_apart(
        self,
    ) -> None:
        # Netto's 200 is saved as not sure, then the café's 50 for certain.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Café", -50)),
        )

        status, stdout, _ = sort(profile_file, typed="groceries\n3\nhousehold\n1\n")

        assert status == EXIT_OK
        assert [line for line in stdout.splitlines() if line.startswith("Saved")] == [
            "Saved. 80% of money out is sorted, 100% of it unsure.",
            "Saved. 100% of money out is sorted, 80% of it unsure.",
        ]


class UnsureListTests(unittest.TestCase):
    def test_confirming_an_unsure_rule_clears_its_mark(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
            rules=NETTO_UNSURE,
        )
        profile = load_profile_file(profile_file)

        status, stdout, stderr = sort(profile_file, "--unsure", typed="c\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert 'Unsure 1 of 1: r-netto, text contains "Netto" -> groceries' in lines
        assert "  1 transaction, 200.00 DKK out" in lines
        assert lines[-1] == "No unsure answers are left."
        assert rules_in(profile) == [
            {
                "id": "r-netto",
                "when": {"description_contains": "Netto"},
                "then": {"category": "groceries"},
            }
        ]

    def test_answering_with_a_category_changes_the_rule_and_clears_its_mark(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
            rules=NETTO_UNSURE,
        )
        profile = load_profile_file(profile_file)
        publication = current_publication(profile)

        status, stdout, stderr = sort(profile_file, "--unsure", typed="household\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert stdout.splitlines()[-1] == "No unsure answers are left."
        assert rules_in(profile) == [
            {
                "id": "r-netto",
                "when": {"description_contains": "Netto"},
                "then": {"category": "household"},
            }
        ]
        assert current_publication(profile) == publication + 1

    def test_status_counts_unsure_as_sorted_and_shows_its_share_apart(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Café", -50)),
            rules=NETTO_UNSURE,
        )

        status_code, stdout, _ = status(profile_file)

        assert status_code == EXIT_OK
        assert "Sorting: 80% of money out is sorted, 100% of it unsure." in (
            stdout.splitlines()
        )


class UnsureSuggestionTests(unittest.TestCase):
    def test_suggestions_learn_nothing_from_unsure_answers(self) -> None:
        # Both "Netto Aarhus" are sorted by an unsure rule, so "Netto
        # Vesterbro" gets no suggestion from them.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Netto Aarhus", -100),
                ("02.03.2026", "Netto Aarhus", -50),
                ("03.03.2026", "Netto Vesterbro", -80),
            ),
            rules=(
                '[[rule]]\nid = "r-aarhus"\nunsure = true\n'
                'when.description_contains = "Netto Aarhus"\n'
                'then.category = "groceries"\n'
            ),
        )

        status, stdout, stderr = sort(profile_file, "--suggestions", terminal=False)

        assert (status, stderr) == (EXIT_OK, "")
        assert stdout.splitlines()[-1] == (
            "  No suggestion: 1 transaction, 80.00 DKK out, 0.00 DKK in"
        )


class UnsureInProductionTests(unittest.TestCase):
    def test_the_unsure_list_refuses_up_front_when_no_backup_is_allowed(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
            rules=NETTO_UNSURE,
            name="production",
        )
        profile = load_profile_file(profile_file)
        # Gold's legacy extracts, which no backup set covers yet.
        (profile.stores / "gold").mkdir()
        before = profile.input_file("rules.toml").read_bytes()

        with mock.patch("subprocess.run", side_effect=clean_checkout):
            status, stdout, stderr = sort(profile_file, "--unsure", typed="c\n")

        assert (status, stdout) == (EXIT_REFUSED_ENVIRONMENT, "")
        assert "holds gold," in stderr
        assert profile.input_file("rules.toml").read_bytes() == before
