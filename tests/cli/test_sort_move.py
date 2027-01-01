# Copyright 2026 Therkel
"""Moving around `budget sort`: back, undo, and a closer look at a group.

`b` at any prompt returns to the one before and writes nothing. `u` takes
back the session's saved answers, the latest first.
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
    snapshot,
)

EXIT_OK = 0
GROUP_PROMPT = "[s] skip  [b] back  [h] keys  [q] quit, or a category ID: "
SAVE_MENU = (
    "[1] Save  [2] Cancel  [3] Not sure  [4] Text  [5] Account  "
    "[6] Money in/out  [7] Priority  [8] Every change  [b] back: "
)


class BackTests(unittest.TestCase):
    def test_b_at_the_save_menu_writes_nothing_and_asks_about_the_group_again(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )
        profile = load_profile_file(profile_file)
        inputs_before = snapshot(profile.inputs)

        status, stdout, stderr = sort(profile_file, typed="groceries\nb\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert f"{SAVE_MENU}b" in lines
        after_back = lines[lines.index(f"{SAVE_MENU}b") + 1 :]
        assert "Group 1 of 1: Netto" in after_back
        assert after_back[-1] == f"{GROUP_PROMPT}q"
        assert snapshot(profile.inputs) == inputs_before

    def test_b_at_the_changes_question_returns_to_the_save_menu(self) -> None:
        # The big Netto is sorted as household; the draft would move it, so
        # saving asks first. Back from that question shows the menu again,
        # where Cancel leaves everything as it was.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -500), ("02.03.2026", "Netto", -100)),
            rules=(
                '[[rule]]\nid = "r-big-netto"\npriority = -10\n'
                'when.description_contains = "Netto"\n'
                'when.amount_max = "-300.00"\nthen.category = "household"\n'
            ),
        )
        profile = load_profile_file(profile_file)
        inputs_before = snapshot(profile.inputs)

        status, stdout, stderr = sort(profile_file, typed="groceries\n1\nb\n2\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        question = "Change sorted transactions too? [y/N, b back]: b"
        assert question in lines
        assert lines[lines.index(question) + 1 :].count(f"{SAVE_MENU}2") == 1
        assert snapshot(profile.inputs) == inputs_before

    def test_b_at_the_group_question_shows_the_skipped_group_again(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Café", -45)),
        )

        status, stdout, stderr = sort(profile_file, typed="s\nb\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        headings = [line for line in stdout.splitlines() if line.startswith("Group ")]
        assert headings == [
            "Group 1 of 2: Netto",
            "Group 2 of 2: Café",
            "Group 1 of 2: Netto",
        ]

    def test_b_after_a_saved_answer_points_to_undo(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Café", -45)),
        )

        status, stdout, stderr = sort(profile_file, typed="groceries\n1\nb\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert lines[lines.index(f"{GROUP_PROMPT}b") + 1 :] == [
            "Netto is saved; u takes it back.",
            f"{GROUP_PROMPT}q",
        ]

    def test_b_in_the_new_category_questions_steps_back_one_question(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Baresso", -45)),
        )
        profile = load_profile_file(profile_file)
        inputs_before = snapshot(profile.inputs)

        status, stdout, stderr = sort(profile_file, typed="n\nCoffee\nb\nb\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        after_n = lines[lines.index(f"{GROUP_PROMPT}n") + 1 :]
        assert after_n[:3] == [
            "Name for the new category, or b back: Coffee",
            "Group for it (food, home, or a new group's ID), or b back: b",
            "Name for the new category, or b back: b",
        ]
        assert "Group 1 of 1: Baresso" in after_n[3:]
        assert after_n[-1] == f"{GROUP_PROMPT}q"
        assert snapshot(profile.inputs) == inputs_before


class UndoTests(unittest.TestCase):
    def test_u_takes_back_the_last_saved_answer_and_asks_about_its_group_again(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Café", -45)),
        )
        profile = load_profile_file(profile_file)
        inputs_before = snapshot(profile.inputs)
        publication_before = current_publication(profile)

        status, stdout, stderr = sort(profile_file, typed="groceries\n1\nu\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert f"{GROUP_PROMPT}u" in lines
        after_undo = lines[lines.index(f"{GROUP_PROMPT}u") + 1 :]
        assert after_undo[:3] == [
            "Took back Netto. 0% of money out is sorted.",
            "",
            "Group 1 of 2: Netto",
        ]
        assert snapshot(profile.inputs) == inputs_before
        assert current_publication(profile) == publication_before + 2

    def test_u_again_takes_back_the_answer_before_until_none_is_left(
        self,
    ) -> None:
        # Føtex stays unsorted, so the session is still asking when u is
        # typed: 200 of 255 kroner out is 78% once Café is taken back.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Netto", -200),
                ("02.03.2026", "Café", -45),
                ("03.03.2026", "Føtex", -10),
            ),
        )
        profile = load_profile_file(profile_file)
        inputs_before = snapshot(profile.inputs)

        status, stdout, stderr = sort(
            profile_file, typed="groceries\n1\nhousehold\n1\nu\nu\nu\nq\n"
        )

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert [line for line in lines if line.startswith("Took back")] == [
            "Took back Café. 78% of money out is sorted.",
            "Took back Netto. 0% of money out is sorted.",
        ]
        assert lines[-2:] == [
            "No answer saved in this session is left to take back.",
            f"{GROUP_PROMPT}q",
        ]
        assert snapshot(profile.inputs) == inputs_before

    def test_u_refuses_when_rules_toml_changed_since_the_answer_was_saved(
        self,
    ) -> None:
        # After the save, as u is typed, the owner adds a note to rules.toml
        # by hand; undo must not throw that edit away.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Café", -45)),
        )
        profile = load_profile_file(profile_file)
        rules_file = profile.input_file("rules.toml")

        def add_note() -> None:
            with rules_file.open("a", encoding="utf-8") as rules:
                rules.write("# checked by hand\n")

        status, stdout, stderr = sort(
            profile_file, typed="groceries\n1\nu\nq\n", meanwhile={2: add_note}
        )

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert lines[lines.index(f"{GROUP_PROMPT}u") + 1] == (
            "rules.toml changed since that answer was saved, so it was not taken back"
        )
        text = rules_file.read_text(encoding="utf-8")
        assert 'id = "r-sort-netto"' in text
        assert text.endswith("# checked by hand\n")

    def test_u_takes_back_a_new_category_with_its_rule(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Baresso", -45), ("02.03.2026", "Netto", -20)),
        )
        profile = load_profile_file(profile_file)
        inputs_before = snapshot(profile.inputs)

        status, _, stderr = sort(profile_file, typed="n\nCoffee\nfood\n1\nu\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert snapshot(profile.inputs) == inputs_before
        assert check(profile_file)[0] == EXIT_OK


class LookCloserTests(unittest.TestCase):
    def test_i_lists_every_transaction_of_the_group_newest_first(self) -> None:
        # Four Netto, so the three examples leave the oldest out; i shows it.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Netto", -10),
                ("02.03.2026", "Netto", -20),
                ("03.03.2026", "Netto", -30),
                ("04.03.2026", "Netto", -40),
            ),
        )

        status, stdout, stderr = sort(profile_file, typed="i\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert lines[lines.index(f"{GROUP_PROMPT}i") + 1 :] == [
            "    04-03-2026  joint-current  -40.00 DKK  Netto",
            "    03-03-2026  joint-current  -30.00 DKK  Netto",
            "    02-03-2026  joint-current  -20.00 DKK  Netto",
            "    01-03-2026  joint-current  -10.00 DKK  Netto",
            f"{GROUP_PROMPT}q",
        ]

    def test_i_shows_a_long_group_twenty_at_a_time(self) -> None:
        # 22 Netto on one day keep their export order; Enter shows the last 2.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(*(("01.03.2026", "Netto", -kroner) for kroner in range(1, 23))),
        )

        status, stdout, stderr = sort(profile_file, typed="i\n\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        shown = lines[lines.index(f"{GROUP_PROMPT}i") + 1 :]
        assert shown[19:] == [
            "    01-03-2026  joint-current  -20.00 DKK  Netto",
            "[Enter] 2 more  [b] back: ",
            "    01-03-2026  joint-current  -21.00 DKK  Netto",
            "    01-03-2026  joint-current  -22.00 DKK  Netto",
            f"{GROUP_PROMPT}q",
        ]

    def test_b_at_the_more_question_stops_the_list(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(*(("01.03.2026", "Netto", -kroner) for kroner in range(1, 23))),
        )

        status, stdout, stderr = sort(profile_file, typed="i\nb\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert lines[lines.index("[Enter] 2 more  [b] back: b") + 1 :] == [
            f"{GROUP_PROMPT}q"
        ]

    def test_m_shows_the_groups_money_out_and_in_per_month(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Netto", -10),
                ("02.03.2026", "Netto", -20),
                ("03.03.2026", "Netto", 5),
            ),
        )

        status, stdout, stderr = sort(profile_file, typed="m\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert lines[lines.index(f"{GROUP_PROMPT}m") + 1 :] == [
            "  03-2026  30.00 DKK out, 5.00 DKK in",
            f"{GROUP_PROMPT}q",
        ]


class KeyListTests(unittest.TestCase):
    def test_h_lists_every_key_the_group_question_takes(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )

        status, stdout, stderr = sort(profile_file, typed="h\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert f"{GROUP_PROMPT}h" in lines
        assert lines[lines.index(f"{GROUP_PROMPT}h") + 1 :] == [
            "  [Enter] take the suggestion  [t] transfer  [n] new category",
            "  [?] list categories  [/text] find one  [001] pick by number",
            "  [i] every transaction  [m] by month  [l] suggestion list",
            "  [p] transfer pairs  [u] undo",
            f"{GROUP_PROMPT}q",
        ]
