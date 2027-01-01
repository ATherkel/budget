# Copyright 2026 Therkel
"""What a draft counts as a change: only a transaction that is sorted now.

An unknown outside the group that the rule also sorts is not a change to a
sorted transaction, and neither is what an edit to the inputs not yet
published does by itself.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from budget.inputs import load_configuration
from budget.inputs.taxonomy import Category, CategoryGroup
from budget.profiles import load_profile_file
from tests.cli.commands import rebuild, sort
from tests.cli.imports import clean_checkout
from tests.cli.test_sort_command import (
    export,
    published_household,
    rules_in,
    snapshot,
)

EXIT_OK = 0


class ChangeBaselineTests(unittest.TestCase):
    def test_an_unknown_the_rule_also_sorts_is_not_a_change(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Netto", -200), ("02.03.2026", "Netto Vesterbro", -45)
            ),
        )

        status, stdout, stderr = sort(profile_file, typed="groceries\n1\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert [line for line in lines if line.startswith("  Also changes")] == []
        assert [rule["id"] for rule in rules_in(load_profile_file(profile_file))] == [
            "r-sort-netto"
        ]

    def test_an_unpublished_edit_to_the_rules_is_not_a_change(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Bilka", -40)),
        )
        profile = load_profile_file(profile_file)
        rules = profile.input_file("rules.toml")
        rules.write_text(
            'format = 1\n\n[[rule]]\nid = "r-bilka"\n'
            'when.description_contains = "Bilka"\nthen.category = "household"\n',
            encoding="utf-8",
        )

        status, stdout, stderr = sort(profile_file, typed="groceries\n2\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert [line for line in lines if line.startswith("  Also changes")] == []


# Two rules of the same priority file Netto differently, so it is unknown.
CONFLICT = """[[rule]]
id = "r-netto-home"
when.description_contains = "Netto"
then.category = "household"

[[rule]]
id = "r-netto-food"
when.description_contains = "Netto"
then.category = "groceries"
"""


class RefusedDraftTests(unittest.TestCase):
    def test_a_refused_draft_stays_in_its_menu_to_be_put_right(self) -> None:
        # At priority 0 the draft ties into the conflict and sorts none of
        # the group; going above one of the rules settles it.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
            CONFLICT,
        )

        status, stdout, stderr = sort(
            profile_file, typed="groceries\n7\nabove r-netto-home\n1\n"
        )

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        refused = lines.index("It sorts none of the group, so it can't be saved.")
        assert lines[refused + 1] == (
            "[2] Cancel  [4] Text  [5] Account  [6] Money in/out  [7] Priority  "
            "[8] Every change  [b] back: 7"
        )
        saved = rules_in(load_profile_file(profile_file))[2]
        assert (saved["id"], saved["priority"]) == ("r-sort-netto", 1)


class ListSaveTests(unittest.TestCase):
    def test_an_accepted_list_waits_for_save_and_b_writes_nothing(self) -> None:
        folder = Path(self.enterContext(TemporaryDirectory()))
        profile_file = published_household(
            folder,
            export(("01.03.2026", "Netto City", -50), ("02.03.2026", "Netto", -200)),
            '[[rule]]\nid = "r-netto-city"\n'
            'when.description_contains = "Netto City"\nthen.category = "groceries"\n',
        )
        before = snapshot(folder)

        status, stdout, stderr = sort(profile_file, typed="l\na\nb\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert "[1] Save  [b] back: b" in stdout.splitlines()
        assert snapshot(folder) == before


class CountWordTests(unittest.TestCase):
    def test_one_transaction_and_one_answer_are_named_in_the_singular(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto City", -50), ("02.03.2026", "Netto", -200)),
            '[[rule]]\nid = "r-netto-city"\n'
            'when.description_contains = "Netto City"\nthen.category = "groceries"\n',
        )

        status, stdout, stderr = sort(profile_file, typed="groceries\n2\nl\na\n1\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert "  1 transaction, 200.00 DKK out, 0.00 DKK in" in lines
        assert "  Sorts 1 of the group's 1 transaction" in lines
        assert "  Sorts 1 of their 1 transaction" in lines
        assert "Saved 1 answer. 100% of money out is sorted." in lines


class BlankTaxonomyTests(unittest.TestCase):
    def test_sorting_from_a_blank_taxonomy_creates_the_group_with_the_category(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )
        profile = load_profile_file(profile_file)
        profile.input_file("taxonomy.toml").write_text("format = 1\n", encoding="utf-8")
        with mock.patch("subprocess.run", side_effect=clean_checkout):
            assert rebuild(profile_file, "--from", "silver")[0] == EXIT_OK

        status, stdout, stderr = sort(
            profile_file, typed="n\nGroceries\nfood\nFood\n1\n1\n"
        )

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert "Group for it: a new group's ID, or b back: food" in lines
        assert "A new group, food. Its name, or b back: Food" in lines
        assert "Money [1] out  [2] in, or b back: 1" in lines
        taxonomy = load_configuration(load_profile_file(profile_file)).taxonomy
        assert taxonomy.groups["food"] == CategoryGroup("food", "Food", "expense")
        assert taxonomy.categories["groceries"] == Category(
            "groceries", "Groceries", "food"
        )
