# Copyright 2026 Therkel
"""`budget sort`: answer the unknown transactions one shop at a time.

Every test drives `main` on a synthetic household: a `danske-csv-v1` export
is imported, and `budget rebuild` publishes its Gold with no rules, so every
transaction starts unknown. The person's answers are typed at a scripted
terminal. Every account, text and amount is invented.
"""

import tomllib
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast
from unittest import mock

from budget.backups import BackupWriteError, complete_backup_sets
from budget.gold.store import GoldStore
from budget.importing import Coverage, import_inbox_file
from budget.locking import writer_lock
from budget.profiles import Profile, load_profile_file
from tests.cli.commands import CTRL_C, check, rebuild, sort
from tests.cli.imports import clean_checkout
from tests.cli.pipelines import prepared
from tests.importing.households import drop

EXIT_OK = 0
EXIT_REFUSED_ENVIRONMENT = 4
EXIT_INTERRUPTED = 130
_HEADER = '"Dato","Kategori","Underkategori","Tekst","Beløb","Saldo","Status","Afstemt"'
OPENING_BALANCE = 1000
TAXONOMY = """\
format = 1

[group.food]
name = "Food"
direction = "expense"

[category.groceries]
name = "Groceries"
group = "food"

[group.home]
name = "Home"
direction = "expense"

[category.household]
name = "Household"
group = "home"
"""


type Row = tuple[str, str, int] | tuple[str, str, int, str, str]


def export(*rows: Row) -> bytes:
    """A `danske-csv-v1` export of (Dato, Tekst, whole kroner) rows.

    A row may end with the bank's Kategori and Underkategori; without them
    it is "Mad", "Dagligvarer". The balances chain from `OPENING_BALANCE`,
    so Silver admits every row.
    """
    lines = [_HEADER]
    balance = OPENING_BALANCE
    for row in rows:
        dato, tekst, kroner = row[0], row[1], row[2]
        kategori, underkategori = row[3:] or ("Mad", "Dagligvarer")
        balance += kroner
        lines.append(
            f'"{dato}"," {kategori} "," {underkategori} ","{tekst}","{kroner},00",'
            f'"{balance},00","Udført","Nej"'
        )
    return "\r\n".join(lines).encode("cp1252")


def published_household(
    folder: Path,
    content: bytes,
    rules: str = "",
    *,
    name: str = "development",
    savings: bytes = b"",
) -> Path:
    """Import one export into a fresh household and publish its Gold.

    `rules` holds `[[rule]]` blocks for `rules.toml`, and `name` names the
    profile. `savings`, when given, is imported too, as the joint savings
    account's export. Returns the profile file to run `budget sort` with.
    """
    built = prepared(folder, name=name)
    built.profile.input_file("taxonomy.toml").write_text(TAXONOMY, encoding="utf-8")
    if rules:
        built.profile.input_file("rules.toml").write_text(
            f"format = 1\n\n{rules}", encoding="utf-8"
        )
    exports = {"joint-current": content, "joint-savings": savings}
    for account_id, export_bytes in exports.items():
        if not export_bytes:
            continue
        source = drop(built.profile, account_id, "danske-20260305.csv", export_bytes)
        with writer_lock(built.profile) as lock:
            import_inbox_file(
                lock,
                source,
                Coverage(covers_from=date(2026, 3, 1), covers_through=date(2026, 3, 4)),
            )
    with mock.patch("subprocess.run", side_effect=clean_checkout):
        assert rebuild(built.profile_file, "--from", "silver")[0] == EXIT_OK
    return built.profile_file


def snapshot(folder: Path) -> dict[str, bytes]:
    """Every file under `folder`, by its relative path."""
    return {
        str(path.relative_to(folder)): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def current_publication(profile: Profile) -> int:
    """The current Gold publication's ID."""
    with GoldStore(profile, read_only=True) as store:
        publication = store.current()
    assert publication is not None
    return publication.publication_id


class ShowGroupsTests(unittest.TestCase):
    def test_the_first_group_is_the_shop_with_the_most_money_out(self) -> None:
        # Café has more transactions, but Netto takes more money out.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Café", -45),
                ("02.03.2026", "Netto", -120),
                ("02.03.2026", "Café", -45),
                ("03.03.2026", "Netto", -80),
                ("04.03.2026", "Café", -45),
            ),
        )

        status, stdout, stderr = sort(profile_file, typed="q\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert "Group 1 of 2: Netto" in lines
        assert "  2 transactions, 200.00 DKK out, 0.00 DKK in" in lines
        assert "Café" not in stdout

    def test_a_classified_transaction_is_neither_shown_nor_counted(self) -> None:
        # Netto is classified by a rule, so its big outflow is not asked about.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Netto", -500),
                ("02.03.2026", "Café", -45),
                ("03.03.2026", "Kiosk", -30),
                ("04.03.2026", "Café", -45),
            ),
            rules=(
                '[[rule]]\nid = "r-netto"\n'
                'when.description_contains = "Netto"\nthen.category = "groceries"\n'
            ),
        )

        status, stdout, stderr = sort(profile_file, typed="q\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert "Group 1 of 2: Café" in lines
        assert "  2 transactions, 90.00 DKK out, 0.00 DKK in" in lines
        assert "Netto" not in stdout

    def test_a_group_shows_its_three_newest_transactions_as_examples(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Netto", -10),
                ("02.03.2026", "Netto", -20),
                ("03.03.2026", "Netto", -30),
                ("04.03.2026", "Netto", -40),
            ),
        )

        status, stdout, stderr = sort(profile_file, typed="q\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        heading = lines.index("Group 1 of 1: Netto")
        assert lines[heading + 2 : heading + 5] == [
            "    04-03-2026  joint-current  -40.00 DKK  Netto",
            "    03-03-2026  joint-current  -30.00 DKK  Netto",
            "    02-03-2026  joint-current  -20.00 DKK  Netto",
        ]
        assert "01-03-2026" not in stdout

    def test_skipping_shows_the_next_group_until_none_is_left(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Café", -45)),
        )

        status, stdout, stderr = sort(profile_file, typed="s\ns\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert "Group 2 of 2: Café" in stdout.splitlines()
        assert stdout.endswith("No groups are left to sort.\n")

    def test_one_shop_is_one_group_whatever_its_payment_words_and_numbers(
        self,
    ) -> None:
        # Case, a terminal number, a date and the payment words differ per row.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Dankort-nota Netto 0412 28.02", -50),
                ("02.03.2026", "NETTO 0412", -50),
                ("03.03.2026", "Café", -45),
                ("03.03.2026", "MobilePay Netto", -50),
                ("04.03.2026", "Visa Netto", -50),
            ),
        )

        status, stdout, stderr = sort(profile_file, typed="q\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert "Group 1 of 2: Netto" in lines
        assert "  4 transactions, 200.00 DKK out, 0.00 DKK in" in lines

    def test_quitting_writes_nothing(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Café", -45)),
        )
        profile = load_profile_file(profile_file)
        inputs_before = snapshot(profile.inputs)
        publication_before = current_publication(profile)

        status, _, stderr = sort(profile_file, typed="s\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert snapshot(profile.inputs) == inputs_before
        assert current_publication(profile) == publication_before


class RefusalTests(unittest.TestCase):
    def test_sort_refuses_without_a_terminal_to_ask_at(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )

        status, stdout, stderr = sort(profile_file, typed="q\n", terminal=False)

        assert (status, stdout) == (EXIT_REFUSED_ENVIRONMENT, "")
        assert stderr == "budget: budget sort asks questions, so run it at a terminal\n"

    def test_sort_refuses_when_nothing_is_published(self) -> None:
        built = prepared(Path(self.enterContext(TemporaryDirectory())))

        status, stdout, stderr = sort(built.profile_file, typed="q\n")

        assert (status, stdout) == (EXIT_REFUSED_ENVIRONMENT, "")
        assert stderr == (
            "budget: nothing is published: Gold has no current publication\n"
        )


def rules_in(profile: Profile) -> list[dict[str, object]]:
    """The `[[rule]]` blocks of the profile's `rules.toml`, as TOML reads them."""
    text = profile.input_file("rules.toml").read_text(encoding="utf-8")
    return cast("list[dict[str, object]]", tomllib.loads(text).get("rule", []))


class SaveTests(unittest.TestCase):
    def test_a_saved_category_answer_writes_its_rule_and_publishes(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "NETTO 0412", -120),
                ("02.03.2026", "Café", -45),
                ("03.03.2026", "Netto", -80),
            ),
        )
        profile = load_profile_file(profile_file)
        publication_before = current_publication(profile)

        status, stdout, stderr = sort(profile_file, typed="groceries\n1\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert 'Draft: text contains "Netto" -> groceries' in lines
        assert "  Sorts 2 of the group's 2 transactions" in lines
        assert "Group 1 of 1: Café" in lines
        assert rules_in(profile) == [
            {
                "id": "r-sort-netto",
                "when": {"description_contains": "Netto"},
                "then": {"category": "groceries"},
            }
        ]
        assert current_publication(profile) == publication_before + 1
        assert check(profile_file)[0] == EXIT_OK

    def test_cancelling_a_draft_writes_nothing_and_asks_the_group_again(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Café", -45)),
        )
        profile = load_profile_file(profile_file)
        inputs_before = snapshot(profile.inputs)

        status, stdout, stderr = sort(profile_file, typed="groceries\n2\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert stdout.splitlines().count("Group 1 of 2: Netto") == 2
        assert snapshot(profile.inputs) == inputs_before

    def test_an_unknown_category_is_refused_and_the_group_asked_again(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Café", -45)),
        )
        profile = load_profile_file(profile_file)
        inputs_before = snapshot(profile.inputs)

        status, stdout, stderr = sort(profile_file, typed="grocery\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert 'taxonomy.toml has no category "grocery"' in lines
        assert lines.count("Group 1 of 2: Netto") == 2
        assert snapshot(profile.inputs) == inputs_before

    def test_sorted_transactions_a_draft_changes_are_listed_and_need_a_yes(
        self,
    ) -> None:
        # The big Netto is already sorted into household by a lower rule; the
        # new rule would move it to groceries, so saving asks first.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Netto", -500),
                ("02.03.2026", "Netto", -100),
                ("03.03.2026", "Netto", -50),
            ),
            rules=(
                '[[rule]]\nid = "r-big-netto"\npriority = -10\n'
                'when.description_contains = "Netto"\n'
                'when.amount_max = "-300.00"\nthen.category = "household"\n'
            ),
        )
        profile = load_profile_file(profile_file)
        inputs_before = snapshot(profile.inputs)

        status, stdout, stderr = sort(profile_file, typed="groceries\n1\nn\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert "  Sorts 2 of the group's 2 transactions" in lines
        assert "  Also changes 1 sorted transaction:" in lines
        card = lines.index("    01-03-2026  Joint current  -500.00 DKK")
        assert lines[card + 1 : card + 3] == [
            "    Netto",
            "    Now: Household  After: Groceries",
        ]
        assert "Change sorted transactions too? [y/N, b back]: n" in lines
        assert snapshot(profile.inputs) == inputs_before

    def test_a_yes_saves_a_draft_that_changes_sorted_transactions(self) -> None:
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

        status, stdout, stderr = sort(profile_file, typed="groceries\n1\ny\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert [rule["id"] for rule in rules_in(profile)] == [
            "r-big-netto",
            "r-sort-netto",
        ]
        assert stdout.endswith("No groups are left to sort.\n")

    def test_a_draft_that_would_unsort_a_transaction_cannot_be_saved(self) -> None:
        # The new rule ties at priority 0 with a rule that files the big Netto
        # elsewhere, and a tie leaves a transaction unknown.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -500), ("02.03.2026", "Netto", -100)),
            rules=(
                '[[rule]]\nid = "r-big-netto"\n'
                'when.description_contains = "Netto"\n'
                'when.amount_max = "-300.00"\nthen.category = "household"\n'
            ),
        )
        profile = load_profile_file(profile_file)
        inputs_before = snapshot(profile.inputs)

        status, stdout, stderr = sort(profile_file, typed="groceries\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        card = lines.index("    01-03-2026  Joint current  -500.00 DKK")
        assert lines[card + 1 : card + 3] == [
            "    Netto",
            "    Now: Household  After: unknown",
        ]
        assert (
            "It would leave 1 sorted transaction unknown, so it can't be saved."
            in lines
        )
        assert snapshot(profile.inputs) == inputs_before

    def test_a_draft_that_sorts_none_of_its_group_cannot_be_saved(self) -> None:
        # A zero amount is neither money in nor out, so no category applies.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", 0)),
        )
        profile = load_profile_file(profile_file)
        inputs_before = snapshot(profile.inputs)

        status, stdout, stderr = sort(profile_file, typed="groceries\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert "  Sorts 0 of the group's 1 transactions" in lines
        assert "It sorts none of the group, so it can't be saved." in lines
        assert snapshot(profile.inputs) == inputs_before

    def test_a_draft_says_in_plain_words_why_part_of_its_group_stays_unknown(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -100), ("02.03.2026", "Netto", 0)),
        )

        status, stdout, stderr = sort(profile_file, typed="groceries\n2\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert "  Sorts 1 of the group's 2 transactions" in lines
        assert (
            "  1 stays unknown: its amount is 0.00, neither money in nor out" in lines
        )

    def test_each_save_shows_the_share_of_money_out_sorted_rounded_down(
        self,
    ) -> None:
        # 199 of 250 kroner out is 79.6%, which shows as 79%, not 80%.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -199), ("02.03.2026", "Café", -51)),
        )

        status, stdout, stderr = sort(profile_file, typed="groceries\n1\nq\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert "Saved. 79% of money out is sorted." in stdout.splitlines()

    def test_answers_ignore_case(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Café", -45)),
        )
        profile = load_profile_file(profile_file)

        status, stdout, stderr = sort(profile_file, typed="Groceries\n1\nS\nQ\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert [rule["then"] for rule in rules_in(profile)] == [
            {"category": "groceries"}
        ]
        assert stdout.endswith("No groups are left to sort.\n")

    def test_a_scripted_session_leaves_nothing_unknown_and_passes_check(
        self,
    ) -> None:
        # "Straße" and "STRASSE" fold to one text, so one answer sorts both.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(
                ("01.03.2026", "Netto 0412", -120),
                ("02.03.2026", "BÄCKEREI STRASSE", -60),
                ("02.03.2026", "Netto 0413", -80),
                ("03.03.2026", "Bäckerei Straße", -40),
                ("04.03.2026", "Ikea", -90),
            ),
        )

        status, stdout, stderr = sort(
            profile_file,
            typed="groceries\n1\ngroceries\n1\nhousehold\n1\n",
        )

        assert (status, stderr) == (EXIT_OK, "")
        assert "Saved. 100% of money out is sorted." in stdout.splitlines()
        assert stdout.endswith("No groups are left to sort.\n")
        assert check(profile_file)[0] == EXIT_OK


class InterruptTests(unittest.TestCase):
    def test_ctrl_c_at_a_prompt_stops_with_one_line_and_keeps_saved_answers(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Café", -45)),
        )
        profile = load_profile_file(profile_file)

        status, _, stderr = sort(profile_file, typed=f"groceries\n1\n{CTRL_C}")

        assert (status, stderr) == (
            EXIT_INTERRUPTED,
            "budget: sorting stopped; every answer saved so far is kept\n",
        )
        assert [rule["id"] for rule in rules_in(profile)] == ["r-sort-netto"]

    def test_the_end_of_input_ends_sorting_as_quitting_does(self) -> None:
        # Ctrl+Z then Enter on Windows, or Ctrl+D elsewhere, ends the input.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )

        status, stdout, stderr = sort(profile_file, typed="")

        assert (status, stderr) == (EXIT_OK, "")
        assert "Group 1 of 1: Netto" in stdout.splitlines()

    def test_ctrl_c_during_a_save_leaves_the_inputs_and_gold_as_before(
        self,
    ) -> None:
        # Ctrl+C lands while Gold is being published, after rules.toml has
        # its new rule: the only moment the two could disagree.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
        )
        profile = load_profile_file(profile_file)
        inputs_before = snapshot(profile.inputs)
        publication_before = current_publication(profile)

        with mock.patch(
            "budget.sort_answers.rebuild_from_gold", side_effect=KeyboardInterrupt
        ):
            status, _, _ = sort(profile_file, typed="groceries\n1\n")

        assert status == EXIT_INTERRUPTED
        assert snapshot(profile.inputs) == inputs_before
        assert current_publication(profile) == publication_before


def sort_in_production(profile_file: Path, typed: str) -> tuple[int, str, str]:
    """Run `budget sort` from a clean checkout, as production requires.

    The Git check is the system boundary, so `subprocess.run` is replaced.
    """
    with mock.patch("subprocess.run", side_effect=clean_checkout):
        return sort(profile_file, typed=typed)


class ProductionTests(unittest.TestCase):
    def test_sort_refuses_before_the_first_question_when_no_backup_is_allowed(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
            name="production",
        )
        profile = load_profile_file(profile_file)
        # Gold's legacy extracts, which no backup set covers yet.
        (profile.stores / "gold").mkdir()

        status, stdout, stderr = sort_in_production(profile_file, "q\n")

        assert (status, stdout) == (EXIT_REFUSED_ENVIRONMENT, "")
        assert "holds gold," in stderr

    def test_a_production_save_is_backed_up(self) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
            name="production",
        )
        profile = load_profile_file(profile_file)
        sets_before = len(complete_backup_sets(profile))

        status, stdout, stderr = sort_in_production(profile_file, "groceries\n1\n")

        assert (status, stderr) == (EXIT_OK, "")
        assert len(complete_backup_sets(profile)) == sets_before + 1
        assert any(line.startswith("Backup set ") for line in stdout.splitlines())

    def test_a_backup_that_fails_after_a_save_says_the_answer_is_published(
        self,
    ) -> None:
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200)),
            name="production",
        )
        profile = load_profile_file(profile_file)
        failure = BackupWriteError("the disk is full")

        with mock.patch("budget.sort_answers.back_up", side_effect=failure):
            status, _, stderr = sort_in_production(profile_file, "groceries\n1\n")

        assert status == EXIT_REFUSED_ENVIRONMENT
        assert stderr.startswith(
            "budget: the answer is saved and published, but no backup set could "
            "be written after it: "
        )
        assert "the disk is full" in stderr
        assert stderr.endswith("Put that right, then run `budget backup`\n")
        assert [rule["id"] for rule in rules_in(profile)] == ["r-sort-netto"]


class ChangedMeanwhileTests(unittest.TestCase):
    def test_a_draft_whose_effect_changed_before_saving_writes_nothing(
        self,
    ) -> None:
        # Between the draft and Save, another command sorts Netto as household,
        # so the draft would now move a sorted transaction the person was
        # never shown.
        profile_file = published_household(
            Path(self.enterContext(TemporaryDirectory())),
            export(("01.03.2026", "Netto", -200), ("02.03.2026", "Café", -45)),
        )
        profile = load_profile_file(profile_file)
        meanwhile_rule = (
            '[[rule]]\nid = "r-household"\n'
            'when.description_contains = "Netto"\nthen.category = "household"\n'
        )

        def sort_netto_as_household() -> None:
            rules = profile.input_file("rules.toml")
            text = rules.read_text(encoding="utf-8")
            rules.write_text(f"{text}\n{meanwhile_rule}", encoding="utf-8")
            rebuilt = rebuild(profile_file)
            assert rebuilt[0] == EXIT_OK, rebuilt

        status, stdout, stderr = sort(
            profile_file,
            typed="groceries\n1\nq\nq\n",
            meanwhile={1: sort_netto_as_household},
        )

        assert (status, stderr) == (EXIT_OK, "")
        lines = stdout.splitlines()
        assert "What it does changed before it was saved, so nothing was." in lines
        assert lines.count('Draft: text contains "Netto" -> groceries') == 2
        assert [rule["id"] for rule in rules_in(profile)] == ["r-household"]
