# Copyright 2026 Therkel
"""`budget sort` sorts the current publication's unknowns, one group at a time.

The household is synthetic: one imported export per account, built through
Silver and published to Gold, with an empty taxonomy and no rules. Every
account, text and amount is invented.
"""

import errno
import sqlite3
import stat
import tempfile
import tomllib
import unittest
from collections.abc import Sequence
from contextlib import ExitStack
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from budget.gold.store import GoldStore
from budget.importing import Coverage, import_inbox_file
from budget.locking import WriterLockHeldError, writer_lock
from budget.profiles import load_profile_file
from budget.rebuilding import rebuild_from_gold, rebuild_from_silver
from tests.cli.commands import check, sort
from tests.cli.imports import clean_checkout, clean_git
from tests.cli.pipelines import TAXONOMY, prepared
from tests.importing.households import ACCOUNTS, drop

EXIT_OK = 0
EXIT_REFUSED_ENVIRONMENT = 4
# The shell's own status for a command stopped by Ctrl+C: 128 + SIGINT.
EXIT_INTERRUPTED = 130
_NOW = datetime(2026, 4, 1, tzinfo=UTC)
# The question after each group, which stdout holds without the answer typed.
_ASKED = (
    "[t] transfer  [n] new category  [s] skip  [b] back  [u] undo  [i] inspect  "
    "[m] months  "
    "[?] category list  [q] quit  or type a word to search: "
)
# The question a draft's next actions ask, held without the answer typed.
_ACTION = "Action: "
# The question for a draft's own text, held without the answer typed.
_TEXT_ASKED = "Text (Enter keeps suggestion; b goes back): "
_HEADER = '"Dato","Kategori","Underkategori","Tekst","Beløb","Saldo","Status","Afstemt"'

type Row = tuple[str, str, str]

CURRENT_ROWS: tuple[Row, ...] = (
    ("02.03.2026", "NETTO 1234 KBH", "-45,00"),
    ("05.03.2026", "NETTO 5678 KBH", "-55,00"),
    ("09.03.2026", "Netto 91 KBH", "-60,00"),
    ("12.03.2026", "NETTO 2 KBH", "-40,00"),
    ("06.03.2026", "Til opsparing", "-100,00"),
    # Small, so the groceries move the most money and are asked first.
    ("10.03.2026", "Løn marts 2026", "50,00"),
)
# Booked a day after it left: Gold still pairs the legs, but they are no
# same-day pair, so the groceries are asked first.
SAVINGS_ROWS: tuple[Row, ...] = (("07.03.2026", "Fra lønkonto", "100,00"),)
# The bank's own labels: most groceries say supermarket, one says baker.
LABELS: dict[str, tuple[str, str]] = {
    "NETTO 1234 KBH": ("Dagligvarer", "Supermarked"),
    "NETTO 5678 KBH": ("Dagligvarer", "Supermarked"),
    "Netto 91 KBH": ("Dagligvarer", "Bager"),
    "NETTO 2 KBH": ("Dagligvarer", "Supermarked"),
    # The bank's own label for "no category".
    "Fra lønkonto": ("Ukategoriseret", "Ukategoriseret"),
}


def _export(rows: Sequence[Row], opening: int) -> bytes:
    """A `danske-csv-v1` export of `rows`, in date order, with chained balances."""
    lines = [_HEADER]
    balance = opening * 100
    for dato, text, amount in sorted(rows, key=lambda row: row[0][:2]):
        balance += int(amount.replace(",", ""))
        saldo = f"{balance // 100},{balance % 100:02d}"
        category, subcategory = LABELS.get(text, ("", ""))
        lines.append(
            f'"{dato}","{category}","{subcategory}","{text}","{amount}","{saldo}",'
            '"Udført","Nej"'
        )
    return "\r\n".join(lines).encode("cp1252")


def _sortable(
    folder: Path,
    *,
    name: str = "development",
    current: Sequence[Row] = CURRENT_ROWS,
    savings: Sequence[Row] = SAVINGS_ROWS,
) -> Path:
    """Publish the household's March with nothing classified; return its profile."""
    base = prepared(folder, name=name)
    profile = base.profile
    profile.input_file("taxonomy.toml").write_text("format = 1\n", encoding="utf-8")
    exports = (
        ("joint-current", _export(current, 1000)),
        ("joint-savings", _export(savings, 0)),
    )
    sources = [
        drop(profile, account, "danske-20260331.csv", content)
        for account, content in exports
    ]
    with writer_lock(profile) as lock:
        for source in sources:
            import_inbox_file(
                lock, source, Coverage(date(2026, 3, 1), date(2026, 3, 31))
            )
        rebuild_from_silver(lock)
        rebuild_from_gold(lock, now=_NOW)
    return base.profile_file


def _types(profile_file: Path) -> dict[str, str]:
    """Each published description's transaction type, in the current publication."""
    profile = load_profile_file(profile_file)
    with GoldStore(profile, read_only=True) as store:
        current = store.current()
        assert current is not None
        gold = store.open(current.publication_id)
        transactions = gold.transactions(
            start_date=date.min, end_date=date.max, account_ids=None
        )
    return {each.description: each.transaction_type for each in transactions}


def _transaction_id(profile_file: Path, description: str) -> str:
    """The ID of the one published transaction with the description."""
    profile = load_profile_file(profile_file)
    with GoldStore(profile, read_only=True) as store:
        current = store.current()
        assert current is not None
        gold = store.open(current.publication_id)
        transactions = gold.transactions(
            start_date=date.min, end_date=date.max, account_ids=None
        )
    (found,) = [t.transaction_id for t in transactions if t.description == description]
    return found


def _write_input(profile_file: Path, name: str, text: str) -> None:
    """Replace one of the household's input files."""
    load_profile_file(profile_file).input_file(name).write_text(text, encoding="utf-8")


def _refuse_deleting_gold_results(profile_file: Path) -> None:
    """Make Gold's store refuse every delete of a stored result's transactions.

    A publish commits before it deletes the results no longer retained, so
    the next publish fails only after its publication is current.
    """
    gold = sqlite3.connect(load_profile_file(profile_file).gold_store)
    try:
        with gold:
            gold.execute(
                "CREATE TRIGGER refuse_deletes BEFORE DELETE ON transactions "
                "BEGIN SELECT RAISE(ABORT, 'deleting is refused'); END"
            )
    finally:
        gold.close()


def _sections(stdout: str, heading: str) -> list[list[str]]:
    """The lines under each `heading`, each up to the next blank line."""
    lines = stdout.splitlines()
    assert heading in lines, stdout
    sections = []
    for start, line in enumerate(lines, start=1):
        if line == heading:
            end = lines.index("", start) if "" in lines[start:] else len(lines)
            sections.append(lines[start:end])
    return sections


def _section(stdout: str, heading: str) -> list[str]:
    """The lines under the first `heading`, up to the next blank line."""
    return _sections(stdout, heading)[0]


def _saved(profile_file: Path) -> tuple[bytes | None, bytes | None, int]:
    """What an answer would change: the rules, the taxonomy and the publication.

    Taken before and after a failed answer, two equal results say nothing was
    written and nothing published.
    """
    profile = load_profile_file(profile_file)
    rules, taxonomy = (
        profile.input_file(name) for name in ("rules.toml", "taxonomy.toml")
    )
    with GoldStore(profile, read_only=True) as store:
        current = store.current()
        assert current is not None
    return (
        rules.read_bytes() if rules.exists() else None,
        taxonomy.read_bytes() if taxonomy.exists() else None,
        current.publication_id,
    )


class ShowingAGroupTests(unittest.TestCase):
    def test_the_biggest_group_comes_first_with_its_count_sum_and_three_examples(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            status, stdout, stderr = sort(profile_file, "q\n")

            assert (status, stderr) == (EXIT_OK, "")
            first = stdout.split("\n\n")[0].splitlines()
            assert first == [
                '"netto kbh": 4 transactions, -200.00 DKK in total',
                "Your answer applies to all 4, and to future ones with this text.",
                "For example:",
                "  2026-03-02  joint-current  -45.00  NETTO 1234 KBH",
                "  2026-03-05  joint-current  -55.00  NETTO 5678 KBH",
                "  2026-03-09  joint-current  -60.00  Netto 91 KBH",
            ]

    def test_a_group_moving_more_money_comes_before_a_bigger_group(self) -> None:
        # One salary moves more money than the four groceries together.
        salary = (*CURRENT_ROWS[:5], ("10.03.2026", "Løn marts 2026", "20000,00"))
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), current=salary)

            _, stdout, _ = sort(profile_file, "q\n")

            assert stdout.splitlines()[0] == (
                '"løn marts": 1 transaction, 20,000.00 DKK in total'
            )

    def test_skipping_shows_each_next_group_until_none_is_left(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            status, stdout, stderr = sort(profile_file, "s\ns\ns\ns\n")

            assert (status, stderr) == (EXIT_OK, "")
            blocks = [block.splitlines() for block in stdout.split("\n\n")]
            # The most money moved first, in or out alike; a tie by its text.
            assert [block[0] for block in blocks] == [
                '"netto kbh": 4 transactions, -200.00 DKK in total',
                _ASKED + '"fra lønkonto": 1 transaction, 100.00 DKK in total',
                _ASKED + '"til opsparing": 1 transaction, -100.00 DKK in total',
                _ASKED + '"løn marts": 1 transaction, 50.00 DKK in total',
                _ASKED + "No group is left to sort.",
            ]
            assert blocks[1][1] == (
                "Your answer applies to this one, and to future ones with this text."
            )

    def test_b_asks_each_group_skipped_again_latest_first(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            status, stdout, stderr = sort(profile_file, "s\ns\nb\nb\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            shown = [line for line in stdout.splitlines() if line.endswith("in total")]
            assert [line.removeprefix(_ASKED) for line in shown] == [
                '"netto kbh": 4 transactions, -200.00 DKK in total',
                '"fra lønkonto": 1 transaction, 100.00 DKK in total',
                '"til opsparing": 1 transaction, -100.00 DKK in total',
                '"fra lønkonto": 1 transaction, 100.00 DKK in total',
                '"netto kbh": 4 transactions, -200.00 DKK in total',
            ]

    def test_b_with_no_group_skipped_says_so_and_asks_again(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            status, stdout, stderr = sort(profile_file, "b\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            assert (
                _ASKED
                + "No skipped group to go back to; u undoes the last answer saved."
            ) in stdout.splitlines(), stdout


# The terminal's escape codes, as ECMA-48 defines them.
_BOLD = "\x1b[1m"
_RESET = "\x1b[0m"
_RED = "\x1b[31m"
_GREEN = "\x1b[32m"
_YELLOW = "\x1b[33m"
# Asks for colour wherever the output goes (force-color.org).
_FORCED = {"FORCE_COLOR": "1"}


class ColourTests(unittest.TestCase):
    def test_asked_for_colour_the_group_heading_is_bold(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            status, stdout, stderr = sort(profile_file, "q\n", environ=_FORCED)

            assert (status, stderr) == (EXIT_OK, "")
            assert stdout.splitlines()[0] == (
                f'{_BOLD}"netto kbh": 4 transactions, -200.00 DKK in total{_RESET}'
            )

    def test_money_out_is_red_and_money_in_green_in_the_examples(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            _, stdout, _ = sort(profile_file, "s\nq\n", environ=_FORCED)

            lines = stdout.splitlines()
            assert (
                f"  2026-03-02  joint-current  {_RED}-45.00{_RESET}  NETTO 1234 KBH"
                in (lines)
            ), stdout
            assert (
                f"  2026-03-07  joint-savings  {_GREEN}100.00{_RESET}  Fra lønkonto"
                in (lines)
            ), stdout

    def test_the_suggestion_is_green(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _with_transfer(Path(directory), "07.03.2026", "07.03.2026")

            _, stdout, _ = sort(profile_file, "q\n", environ=_FORCED)

            suggested = "Suggested: transfer (1 pair in and out on the same day)"
            assert f"{_GREEN}{suggested}{_RESET}" in stdout.splitlines(), stdout

    def test_a_drafts_headings_are_bold(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _with_transfer(Path(directory), "07.03.2026", "07.03.2026")

            # Enter drafts the transfer, 6 inspects its rows, b goes back,
            # 8 cancels the draft.
            _, stdout, _ = sort(profile_file, "\n6\nb\n8\nq\n", environ=_FORCED)

            lines = stdout.splitlines()
            for heading in (
                "FUTURE MATCHING CRITERIA",
                "WHAT WOULD CHANGE",
                "NEXT ACTIONS",
            ):
                assert f"{_BOLD}{heading}{_RESET}" in lines, heading
            # A paged heading is bold, and its page number plain.
            inspected = "ALL MATCHES AND CLASSIFICATION CHANGES"
            assert f"{_BOLD}{inspected}{_RESET} · page 1/1" in lines, stdout

    def test_the_keys_to_type_are_yellow(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _with_transfer(Path(directory), "07.03.2026", "07.03.2026")

            _, stdout, _ = sort(profile_file, "\n8\nq\n", environ=_FORCED)

            # The group's question, and the draft's next actions.
            assert f"{_YELLOW}[s]{_RESET} skip" in stdout, stdout
            assert f"{_YELLOW}[Enter]{_RESET} transfer" in stdout, stdout
            assert f"{_YELLOW}[7]{_RESET} Save" in stdout.splitlines(), stdout

    def test_a_drafts_markers_stay_plain(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _with_transfer(Path(directory), "07.03.2026", "07.03.2026")

            _, stdout, _ = sort(profile_file, "\n8\nq\n", environ=_FORCED)

            # A marker in brackets says what the draft holds; it is no key.
            assert "  Priority: [default] 0" in stdout.splitlines(), stdout

    def test_an_empty_no_color_leaves_colour_on(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            # no-color.org: only a non-empty NO_COLOR turns colour off.
            environ = {"NO_COLOR": ""}
            _, stdout, _ = sort(profile_file, "q\n", environ=environ, terminal=True)

            assert stdout.startswith(_BOLD), stdout

    def test_a_terminal_gets_colour_unasked(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            _, stdout, _ = sort(profile_file, "q\n", terminal=True)

            assert stdout.startswith(_BOLD + '"netto kbh"'), stdout

    def test_a_dumb_terminal_gets_no_colour(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            environ = {"TERM": "dumb"}
            _, stdout, _ = sort(profile_file, "q\n", environ=environ, terminal=True)

            assert "\x1b[" not in stdout, stdout

    def test_no_color_turns_colour_off_even_when_asked_for(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            # no-color.org: any non-empty NO_COLOR wins.
            environ = {**_FORCED, "NO_COLOR": "1"}
            _, stdout, _ = sort(profile_file, "q\n", environ=environ, terminal=True)

            assert "\x1b[" not in stdout, stdout


class InspectingAGroupTests(unittest.TestCase):
    def test_i_pages_every_transaction_in_the_group_then_asks_again(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            _, stdout, _ = sort(profile_file, "i\nn\nb\nq\n")

            lines = stdout.splitlines()
            headings = [line for line in lines if line.startswith("TRANSACTIONS")]
            assert headings == ["TRANSACTIONS · page 1/2", "TRANSACTIONS · page 2/2"]
            # Three a page: the fourth grocery, the latest, is alone on page 2.
            last = lines.index("TRANSACTIONS · page 2/2")
            assert lines[last + 1 : last + 6] == [
                _transaction_id(profile_file, "NETTO 2 KBH"),
                '  Description: "NETTO 2 KBH"',
                "  Booked / account: 2026-03-12; joint-current",
                "  Amount / direction: -40.00 DKK; outgoing",
                "Navigation: n next; p previous; b back",
            ]
            # Back asks about the same group again.
            assert stdout.count('"netto kbh": 4 transactions') == 2


def _with_transfer(folder: Path, day_out: str, day_in: str) -> Path:
    """Publish the household with one more transfer, "Overførsel", each leg its day.

    It moves less money than the groceries, so money alone asks it later.
    """
    return _sortable(
        folder,
        current=(*CURRENT_ROWS, (day_out, "Overførsel", "-50,00")),
        savings=(*SAVINGS_ROWS, (day_in, "Overførsel", "50,00")),
    )


class TransferPairTests(unittest.TestCase):
    def test_a_same_day_pair_with_one_text_is_asked_first_as_a_transfer(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _with_transfer(Path(directory), "07.03.2026", "07.03.2026")

            _, stdout, _ = sort(profile_file, "q\n")

            first = stdout.split("\n\n")[0].splitlines()
            assert first[0] == '"overførsel": 2 transactions, 0.00 DKK in total'
            assert "Suggested: transfer (1 pair in and out on the same day)" in first

    def test_enter_and_save_sort_both_legs_as_one_transfer(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _with_transfer(Path(directory), "07.03.2026", "07.03.2026")

            # Enter takes the suggestion; Save applies it.
            status, _, stderr = sort(profile_file, "\n7\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            profile = load_profile_file(profile_file)
            with GoldStore(profile, read_only=True) as store:
                current = store.current()
                assert current is not None
                transactions = store.open(current.publication_id).transactions(
                    start_date=date.min, end_date=date.max, account_ids=None
                )
            assert [
                t.transaction_type
                for t in transactions
                if t.description == "Overførsel"
            ] == ["transfer", "transfer"]

    def test_a_same_day_pair_with_two_texts_is_asked_first_as_a_transfer(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(
                Path(directory),
                current=(*CURRENT_ROWS, ("08.03.2026", "Opsparing marts", "-50,00")),
                savings=(*SAVINGS_ROWS, ("08.03.2026", "Fra Anders", "50,00")),
            )

            # Enter takes the suggestion for the first leg; Save pairs both.
            status, stdout, stderr = sort(profile_file, "\n7\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            first = stdout.split("\n\n")[0].splitlines()
            assert first[0] == '"fra anders": 1 transaction, 50.00 DKK in total'
            assert "Suggested: transfer (1 pair in and out on the same day)" in first
            types = _types(profile_file)
            assert (types["Fra Anders"], types["Opsparing marts"]) == (
                "transfer",
                "transfer",
            )

    def test_a_pair_on_different_days_is_not_suggested_as_a_transfer(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _with_transfer(Path(directory), "07.03.2026", "08.03.2026")

            _, stdout, _ = sort(profile_file, "q\n")

            assert stdout.startswith('"netto kbh": 4 transactions')
            assert "Suggested: transfer" not in stdout


def _two_pairs(folder: Path) -> Path:
    """Publish the household with two same-day transfers between its accounts.

    "Overførsel" leaves and lands with one text; the savings transfer has a
    text on each side.
    """
    return _sortable(
        folder,
        current=(
            *CURRENT_ROWS,
            ("07.03.2026", "Overførsel", "-50,00"),
            ("08.03.2026", "Opsparing marts", "-30,00"),
        ),
        savings=(
            *SAVINGS_ROWS,
            ("07.03.2026", "Overførsel", "50,00"),
            ("08.03.2026", "Fra Anders", "30,00"),
        ),
    )


# The question while transfer pairs wait, without the answer typed.
_PAIRS_ASKED = "[Enter] transfer  [p] pairs  " + _ASKED
# The list of pairs as `p` shows it, every pair ticked. The arrow is ASCII so
# a Windows console page such as cp1252 can print it.
_PAIRS_LISTED = [
    "TRANSFER PAIRS",
    (
        '[1] [x] 2026-03-07  50.00 DKK  joint-current "Overførsel" '
        '-> joint-savings "Overførsel"'
    ),
    (
        '[2] [x] 2026-03-08  30.00 DKK  joint-current "Opsparing marts" '
        '-> joint-savings "Fra Anders"'
    ),
    "Pairs that share a text tick together: one rule covers the text.",
    "Type a number to tick or untick it; [a] accept the ticked; [b] back",
]


def _monthly_pairs(folder: Path) -> Path:
    """Publish `_two_pairs`' household with "Overførsel" made again on the 14th."""
    return _sortable(
        folder,
        current=(
            *CURRENT_ROWS,
            ("07.03.2026", "Overførsel", "-50,00"),
            ("08.03.2026", "Opsparing marts", "-30,00"),
            ("14.03.2026", "Overførsel", "-50,00"),
        ),
        savings=(
            *SAVINGS_ROWS,
            ("07.03.2026", "Overførsel", "50,00"),
            ("08.03.2026", "Fra Anders", "30,00"),
            ("14.03.2026", "Overførsel", "50,00"),
        ),
    )


class AcceptingTransferPairsTests(unittest.TestCase):
    def test_the_question_offers_every_pair_while_pairs_wait(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _two_pairs(Path(directory))

            _, stdout, _ = sort(profile_file, "q\n")

            assert _PAIRS_ASKED in stdout, stdout

    def test_p_says_so_when_no_pair_waits(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            status, stdout, stderr = sort(profile_file, "p\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            assert "No transfer pair waits." in stdout, stdout
            assert "TRANSFER PAIRS" not in stdout, stdout

    def test_p_lists_every_pair_ticked_and_b_goes_back_writing_nothing(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _two_pairs(Path(directory))
            before = _saved(profile_file)

            status, stdout, stderr = sort(profile_file, "p\nb\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            lines = stdout.splitlines()
            assert "TRANSFER PAIRS" in lines, stdout
            start = lines.index("TRANSFER PAIRS")
            assert lines[start : start + 5] == _PAIRS_LISTED
            assert _saved(profile_file) == before
            # Back asks the same group again.
            assert stdout.count('"overførsel": 2 transactions') == 2, stdout

    def test_a_number_unticks_its_pair_and_ticks_it_again(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _two_pairs(Path(directory))

            _, stdout, _ = sort(profile_file, "p\n1\n1\nb\nq\n")

            listed = _sections(stdout, "TRANSFER PAIRS")
            assert [section[:2] for section in listed] == [
                _PAIRS_LISTED[1:3],
                [_PAIRS_LISTED[1].replace("[x]", "[ ]"), _PAIRS_LISTED[2]],
                _PAIRS_LISTED[1:3],
            ]

    def test_unticking_a_pair_unticks_every_pair_sharing_its_text(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _monthly_pairs(Path(directory))

            # Untick the second "Overførsel", accept the rest, then save.
            _, stdout, _ = sort(profile_file, "p\n3\na\ny\nq\n")

            unticked = _sections(stdout, "TRANSFER PAIRS")[1]
            assert [line[:7] for line in unticked[:3]] == [
                "[1] [ ]",
                "[2] [x]",
                "[3] [ ]",
            ], stdout
            types = _types(profile_file)
            assert (types["Overførsel"], types["Fra Anders"]) == (
                "unknown",
                "transfer",
            )

    def test_a_save_whose_impact_changed_writes_nothing_and_lists_the_pairs_again(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _two_pairs(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            # While `y` is typed, a rule sorts the savings pair's outgoing leg
            # and is published, as an edit and `budget rebuild` would.
            rules = (
                'format = 1\n\n[[rule]]\nid = "r-hand"\n'
                'when.description_contains = "opsparing"\n'
                'then.category = "groceries"\n'
            )
            typed: list[None] = []

            def sort_the_savings() -> None:
                typed.append(None)
                if len(typed) == 3:
                    _write_input(profile_file, "rules.toml", rules)
                    _republish(profile_file)

            status, stdout, stderr = sort(
                profile_file, "p\na\ny\nb\nq\n", each_line=sort_the_savings
            )

            assert (status, stderr) == (EXIT_OK, "")
            assert (
                "Save: What these rules change has changed since they were shown: "
                "nothing was written. Here are the pairs again."
            ) in stdout.splitlines(), stdout
            # Read again, the list no longer holds the sorted savings pair.
            listed = _sections(stdout, "TRANSFER PAIRS")[-1]
            assert listed[:2] == [_PAIRS_LISTED[1], _PAIRS_LISTED[3]], stdout
            written = load_profile_file(profile_file).input_file("rules.toml")
            assert written.read_text(encoding="utf-8") == rules

    def test_an_accept_that_sorts_none_of_the_ticked_pairs_is_refused(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _two_pairs(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            # Two rules disagree about "Overførsel", so a third cannot sort it.
            _write_input(
                profile_file,
                "rules.toml",
                'format = 1\n\n[[rule]]\nid = "r-hand-a"\n'
                'when.description_contains = "overførsel"\n'
                'then.category = "groceries"\n\n'
                '[[rule]]\nid = "r-hand-b"\n'
                'when.description_contains = "overførsel"\n'
                "then.transfer_claim = true\n",
            )
            _republish(profile_file)
            before = _saved(profile_file)

            # Untick the savings pair, so only "Overførsel" is accepted.
            _, stdout, _ = sort(profile_file, "p\n2\na\nb\nq\n")

            # Said after the typed `a`, so on the prompt's line.
            assert (
                "Pairs: CANNOT APPLY: the rules would sort none of the ticked pairs: "
                "other rules hold them."
            ) in stdout.splitlines(), stdout
            assert "[y] save  [b] back" not in stdout, stdout
            assert _saved(profile_file) == before

    def test_the_impact_says_how_far_the_rules_reach_past_the_pairs(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(
                Path(directory),
                current=(
                    *CURRENT_ROWS,
                    ("07.03.2026", "Overførsel", "-50,00"),
                    # No leg lands for it, but its text is a pair's.
                    ("12.03.2026", "Overførsel", "-20,00"),
                ),
                savings=(*SAVINGS_ROWS, ("07.03.2026", "Overførsel", "50,00")),
            )

            _, stdout, _ = sort(profile_file, "p\na\nb\nb\nq\n")

            assert (
                "Direct matches: the rules would match 3 transactions directly: "
                "2 in the ticked pairs and 1 elsewhere."
            ) in _section(stdout, "WHAT WOULD CHANGE"), stdout

    def test_accepting_shows_one_impact_and_y_saves_only_the_ticked_pairs(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _two_pairs(Path(directory))

            # Untick the savings pair, accept the rest, then save.
            status, stdout, stderr = sort(profile_file, "p\n2\na\ny\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            changed = _section(stdout, "WHAT WOULD CHANGE")
            assert changed[0].startswith("Newly sorted 2, sorted differently 0,")
            types = _types(profile_file)
            assert types["Overførsel"] == "transfer"
            assert (types["Opsparing marts"], types["Fra Anders"]) == (
                "unknown",
                "unknown",
            )

    def test_accepting_lists_the_sorted_transactions_it_would_change(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(
                Path(directory),
                current=(
                    *CURRENT_ROWS,
                    ("07.03.2026", "Overførsel", "-50,00"),
                    # Sorted already, by a rule for this text from the 12th.
                    ("12.03.2026", "Overførsel", "-20,00"),
                ),
                savings=(*SAVINGS_ROWS, ("07.03.2026", "Overførsel", "50,00")),
            )
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _write_input(
                profile_file,
                "rules.toml",
                'format = 1\n\n[[rule]]\nid = "r-hand-late"\n'
                'when.description_contains = "overførsel"\n'
                "when.date_from = 2026-03-12\n"
                'then.category = "groceries"\n',
            )
            _republish(profile_file)

            _, stdout, _ = sort(profile_file, "p\na\nb\nb\nq\n")

            changed = _section(stdout, "ALREADY-SORTED TRANSACTIONS THAT WOULD CHANGE")
            assert changed[0] == "  Count: 1 transaction in total.", stdout

    def test_the_impact_shows_two_changed_rows_and_l_pages_them_all(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(
                Path(directory),
                current=(
                    *CURRENT_ROWS,
                    ("07.03.2026", "Overførsel", "-50,00"),
                    # Sorted already, by a rule for this text from the 12th.
                    ("12.03.2026", "Overførsel", "-20,00"),
                    ("13.03.2026", "Overførsel", "-21,00"),
                    ("14.03.2026", "Overførsel", "-22,00"),
                ),
                savings=(*SAVINGS_ROWS, ("07.03.2026", "Overførsel", "50,00")),
            )
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _write_input(
                profile_file,
                "rules.toml",
                'format = 1\n\n[[rule]]\nid = "r-hand-late"\n'
                'when.description_contains = "overførsel"\n'
                "when.date_from = 2026-03-12\n"
                'then.category = "groceries"\n',
            )
            _republish(profile_file)

            # Accept, list the changes, back to the save, back, back.
            _, stdout, _ = sort(profile_file, "p\na\nl\nb\nb\nb\nq\n")

            lines = stdout.splitlines()
            assert "  Change: 2 of 3" in lines, stdout
            assert "  Change: 3 of 3" not in lines, stdout
            assert "1 more can be inspected with [l] List the changes." in lines
            assert (
                "ALREADY-SORTED TRANSACTIONS THAT WOULD CHANGE · page 1/1" in lines
            ), stdout
            # Back from the pages, the save is asked again.
            assert stdout.count("[y] save  [b] back") == 2, stdout

    def test_back_from_the_impact_writes_nothing_and_lists_them_again(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _two_pairs(Path(directory))
            before = _saved(profile_file)

            _, stdout, _ = sort(profile_file, "p\na\nb\nb\nq\n")

            assert "[y] save  [b] back" in stdout.splitlines(), stdout
            assert len(_sections(stdout, "TRANSFER PAIRS")) == 2
            assert _saved(profile_file) == before

    def test_accepting_with_no_pair_ticked_says_so_and_lists_them_again(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _two_pairs(Path(directory))
            before = _saved(profile_file)

            _, stdout, _ = sort(profile_file, "p\n1\n2\na\nb\nq\n")

            assert "WHAT WOULD CHANGE" not in stdout, stdout
            # Said after the typed `a`, so on the prompt's line.
            assert "Pairs: No pair is ticked." in stdout.splitlines(), stdout
            assert len(_sections(stdout, "TRANSFER PAIRS")) == 4
            assert _saved(profile_file) == before


class SortingEverythingTests(unittest.TestCase):
    def test_a_session_from_blank_inputs_leaves_nothing_unknown_and_passes_check(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            answers = [
                *("n", "Dagligvarer", "Mad", "", "7"),  # netto kbh, a new group
                *("t", "7"),  # fra lønkonto
                *("n", "Løn", "Indkomst", "", "7"),  # løn marts, offered income
                *("t", "7"),  # til opsparing, the other leg
            ]

            status, stdout, stderr = sort(profile_file, "\n".join(answers) + "\n")

            assert (status, stderr) == (EXIT_OK, "")
            assert set(_types(profile_file).values()) == {
                "expense",
                "income",
                "transfer",
            }
            assert stdout.endswith("No group is left to sort.\n")
            assert check(profile_file) == (EXIT_OK, "No problems found.\n", "")


class ProductionTests(unittest.TestCase):
    def test_each_published_answer_writes_a_backup_set(self) -> None:
        with (
            TemporaryDirectory() as directory,
            mock.patch("subprocess.run", side_effect=clean_checkout),
        ):
            profile_file = _sortable(Path(directory), name="production")
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            status, stdout, stderr = sort(profile_file, "groceries\n7\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            # Save after the impact, the backup line, then the progress line.
            backup = _section(stdout, "NEXT ACTIONS")[-2]
            assert backup.startswith(_ACTION + "Backup   backup set ")
            assert backup.endswith(" written")

    def test_a_failure_after_gold_published_is_still_followed_by_a_backup_set(
        self,
    ) -> None:
        with (
            TemporaryDirectory() as directory,
            mock.patch("subprocess.run", side_effect=clean_checkout),
        ):
            profile_file = _sortable(Path(directory), name="production")
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            sort(profile_file, "groceries\n7\nq\n")
            _refuse_deleting_gold_results(profile_file)
            sets = set(load_profile_file(profile_file).backup_path(".").iterdir())

            status, stdout, stderr = sort(profile_file, "t\n7\nq\n")

            assert status == EXIT_REFUSED_ENVIRONMENT
            assert "the answer was published as publication" in stderr
            written = set(load_profile_file(profile_file).backup_path(".").iterdir())
            assert len(written - sets) == 1, "no backup set followed the publication"
            new = (written - sets).pop()
            assert f"Backup   backup set {new.name} written" in stdout

    def test_a_failure_after_gold_published_names_a_backup_that_failed_too(
        self,
    ) -> None:
        with (
            TemporaryDirectory() as directory,
            mock.patch("subprocess.run", side_effect=clean_checkout),
        ):
            profile_file = _sortable(Path(directory), name="production")
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            sort(profile_file, "groceries\n7\nq\n")
            _refuse_deleting_gold_results(profile_file)
            # The clock names the set after a folder that already exists.
            profile = load_profile_file(profile_file)
            profile.backup_path(_NOW.strftime("%Y-%m-%dT%H-%M-%S.%fZ")).mkdir()
            clock = mock.Mock(wraps=datetime)
            clock.now.return_value = _NOW

            with mock.patch("budget.sorting.saving.datetime", clock):
                status, _, stderr = sort(profile_file, "t\n7\nq\n")

            assert status == EXIT_REFUSED_ENVIRONMENT
            assert "the answer was published as publication" in stderr
            assert "deleting is refused" in stderr
            assert stderr.rstrip().endswith(
                "No backup set could be written either: the backup set could not "
                f"be written: a set named {_NOW.strftime('%Y-%m-%dT%H-%M-%S.%fZ')} "
                "already exists, and is never replaced; nothing was published. "
                "Put that right, then run `budget backup`"
            ), stderr

    def test_uncommitted_code_is_refused_before_anything_is_asked(self) -> None:
        with TemporaryDirectory() as directory:
            with mock.patch("subprocess.run", side_effect=clean_checkout):
                profile_file = _sortable(Path(directory), name="production")
            dirty = clean_git()
            dirty.stdout = " M src/budget/sorting.py\n"

            with mock.patch("subprocess.run", return_value=dirty):
                status, stdout, stderr = sort(profile_file, "groceries\n7\nq\n")

            assert (status, stdout) == (EXIT_REFUSED_ENVIRONMENT, "")
            assert "uncommitted" in stderr

    def test_code_changed_while_an_answer_is_typed_is_refused_before_saving(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            with mock.patch("subprocess.run", side_effect=clean_checkout):
                profile_file = _sortable(Path(directory), name="production")
                _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            before = _saved(profile_file)
            edited: list[bool] = []

            def git(arguments: list[str], **options: object) -> mock.Mock:
                # Clean when sort starts; edited once the answer is typed.
                completed = clean_checkout(arguments, **options)
                if edited:
                    completed.stdout = " M src/budget/sorting/writing.py\n"
                return completed

            with mock.patch("subprocess.run", side_effect=git):
                status, _, stderr = sort(
                    profile_file,
                    "groceries\n7\nq\n",
                    each_line=lambda: edited.append(True),
                )

            assert status == EXIT_REFUSED_ENVIRONMENT
            assert "uncommitted" in stderr
            assert _saved(profile_file) == before

    def test_a_backup_that_fails_after_publishing_says_the_answer_was_published(
        self,
    ) -> None:
        with (
            TemporaryDirectory() as directory,
            mock.patch("subprocess.run", side_effect=clean_checkout),
        ):
            profile_file = _sortable(Path(directory), name="production")
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            # The clock names the set after a folder that already exists, and
            # a set never replaces another, so it cannot be written.
            profile = load_profile_file(profile_file)
            profile.backup_path(_NOW.strftime("%Y-%m-%dT%H-%M-%S.%fZ")).mkdir()
            clock = mock.Mock(wraps=datetime)
            clock.now.return_value = _NOW

            with mock.patch("budget.sorting.saving.datetime", clock):
                status, _, stderr = sort(profile_file, "groceries\n7\nq\n")

            assert status == EXIT_REFUSED_ENVIRONMENT
            assert stderr.startswith(
                "budget: the answer was published, but no backup set could be "
                "written after it: "
            )
            assert stderr.rstrip().endswith("Put that right, then run `budget backup`")
            assert _types(profile_file)["NETTO 1234 KBH"] == "expense"

    def test_an_answer_no_backup_could_follow_writes_and_publishes_nothing(
        self,
    ) -> None:
        with (
            TemporaryDirectory() as directory,
            mock.patch("subprocess.run", side_effect=clean_checkout),
        ):
            profile_file = _sortable(Path(directory), name="production")
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            before = _saved(profile_file)
            stray = load_profile_file(profile_file).stores / "extra.db"

            def add_a_store_no_set_covers() -> None:
                # It appears while the person types the answer.
                stray.write_bytes(b"SQLite format 3\x00")

            status, _, stderr = sort(
                profile_file, "groceries\n7\nq\n", each_line=add_a_store_no_set_covers
            )

            assert status == EXIT_REFUSED_ENVIRONMENT
            assert "extra.db" in stderr
            assert _saved(profile_file) == before

    def test_a_store_no_backup_covers_is_refused_before_anything_is_asked(
        self,
    ) -> None:
        with (
            TemporaryDirectory() as directory,
            mock.patch("subprocess.run", side_effect=clean_checkout),
        ):
            profile_file = _sortable(Path(directory), name="production")
            stray = load_profile_file(profile_file).stores / "extra.db"
            stray.write_bytes(b"SQLite format 3\x00")

            status, stdout, stderr = sort(profile_file, "groceries\n7\nq\n")

            assert (status, stdout) == (EXIT_REFUSED_ENVIRONMENT, "")
            assert "extra.db" in stderr


class QuittingTests(unittest.TestCase):
    def test_input_ending_quits_and_keeps_every_rule_written(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # No `q`: the input ends at the next question.
            status, _, stderr = sort(profile_file, "groceries\n7\n")

            assert (status, stderr) == (EXIT_OK, "")
            assert _types(profile_file)["NETTO 2 KBH"] == "expense"

    def test_ctrl_c_at_the_question_stops_in_one_line_keeping_every_rule_saved(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            status, _, stderr = _sort_until_ctrl_c(profile_file, "groceries\n7\n")

            assert (status, stderr) == (
                EXIT_INTERRUPTED,
                "budget: sorting stopped; every answer saved so far is kept.\n",
            )
            assert _types(profile_file)["NETTO 2 KBH"] == "expense"


def _sort_until_ctrl_c(
    profile_file: Path, typed: str, *, environ: dict[str, str] | None = None
) -> tuple[int, str, str]:
    """Run `budget sort` on `typed`, then press Ctrl+C at the next question.

    A Ctrl+C that escapes `budget` fails the test instead of stopping the run.
    """
    answers = typed.count("\n")
    asked = 0

    def press() -> None:
        nonlocal asked
        asked += 1
        if asked > answers:
            raise KeyboardInterrupt

    try:
        return sort(profile_file, typed, each_line=press, environ=environ)
    except KeyboardInterrupt:
        escaped = "Ctrl+C escaped budget sort as a traceback"
        raise AssertionError(escaped) from None


TWO_GROUPS = """\
format = 1

[group.food]
name = "Food"
direction = "expense"

[group.home]
name = "Home"
direction = "expense"

[category.groceries]
name = "Groceries"
group = "food"

[category.rent]
name = "Rent"
group = "home"

[category.eating-out]
name = "Eating out"
group = "food"
"""


class CategoryListTests(unittest.TestCase):
    def test_a_group_lists_no_category_unless_asked(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TWO_GROUPS)

            _, stdout, _ = sort(profile_file, "q\n")

            # The group's own lines end with its examples: no category follows.
            assert stdout.split("\n\n")[0].splitlines()[-1] == (
                "  2026-03-09  joint-current  -60.00  Netto 91 KBH"
            )

    def test_a_question_mark_opens_the_category_list_in_the_default_app(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TWO_GROUPS)
            opened: list[str] = []

            # The default app is the system boundary: record what it is given.
            with (
                mock.patch.object(tempfile, "tempdir", directory),
                mock.patch(
                    "budget.sorting.conversation.open_in_default_app",
                    side_effect=lambda path: opened.append(
                        path.read_text(encoding="utf-8")
                    ),
                ),
            ):
                _, stdout, _ = sort(profile_file, "?\nq\n")

            # Numbered in taxonomy.toml's order, so rent, declared second, is 002.
            listed = (
                "# Categories\n"
                "\n## Food\n\n"
                "- [001] Groceries (groceries)\n- [003] Eating out (eating-out)\n"
                "\n## Home\n\n- [002] Rent (rent)\n"
            )
            assert opened == [listed]
            assert stdout.split("\n\n")[1].splitlines() == [
                _ASKED + "Opened the category list in your editor. "
                "Type a number from it, a word to search, or an id."
            ]

    def test_a_number_from_the_list_picks_its_category_with_or_without_zeros(
        self,
    ) -> None:
        for typed in ("2", "002"):
            with self.subTest(typed=typed), TemporaryDirectory() as directory:
                profile_file = _sortable(Path(directory))
                _write_input(profile_file, "taxonomy.toml", TWO_GROUPS)

                # Rent is [002] in the list: declared second in taxonomy.toml.
                status, _, stderr = sort(profile_file, f"{typed}\n7\nq\n")

                assert (status, stderr) == (EXIT_OK, "")
                rules = tomllib.loads(
                    load_profile_file(profile_file)
                    .input_file("rules.toml")
                    .read_text(encoding="utf-8")
                )
                assert [rule["then"] for rule in rules.get("rule", [])] == [
                    {"category": "rent"}
                ]

    def test_a_number_no_category_has_says_so_and_writes_nothing(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TWO_GROUPS)
            rules = load_profile_file(profile_file).input_file("rules.toml")
            before = rules.read_bytes()

            # The list numbers three categories: 004 is none of them.
            _, stdout, _ = sort(profile_file, "004\nq\n")

            assert rules.read_bytes() == before
            assert stdout.split("\n\n")[1].splitlines() == [
                _ASKED + "No category has number 004. Type ? for the list."
            ]

    def test_only_ascii_digits_are_a_number_and_a_huge_one_is_just_unknown(
        self,
    ) -> None:
        huge = "9" * 5000
        answers = {
            # Arabic-Indic three: a search, not category 003.
            "٣": 'No category matches "٣".',
            # Too long for int() by default: still only an unknown number.
            huge: f"No category has number {huge}. Type ? for the list.",
        }
        for typed, said in answers.items():
            with self.subTest(typed=typed[:5]), TemporaryDirectory() as directory:
                profile_file = _sortable(Path(directory))
                _write_input(profile_file, "taxonomy.toml", TWO_GROUPS)

                status, stdout, stderr = sort(profile_file, f"{typed}\nq\n")

                assert (status, stderr) == (EXIT_OK, "")
                assert stdout.split("\n\n")[1].splitlines() == [_ASKED + said]

    def test_a_category_whose_id_is_a_number_is_picked_by_its_id_first(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            # Its ID is "1", but groceries holds number 001.
            _write_input(
                profile_file,
                "taxonomy.toml",
                TWO_GROUPS + '\n[category.1]\nname = "One"\ngroup = "home"\n',
            )

            status, _, stderr = sort(profile_file, "1\n7\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            rules = tomllib.loads(
                load_profile_file(profile_file)
                .input_file("rules.toml")
                .read_text(encoding="utf-8")
            )
            assert [rule["then"] for rule in rules.get("rule", [])] == [
                {"category": "1"}
            ]

    def test_a_category_the_list_leaves_out_has_no_number_to_pick(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            # Its group is missing, so the list leaves it out, yet it is first.
            _write_input(
                profile_file,
                "taxonomy.toml",
                TWO_GROUPS.replace(
                    "[group.food]",
                    '[category.orphan]\nname = "Orphan"\ngroup = "gone"\n\n'
                    "[group.food]",
                ),
            )
            rules = load_profile_file(profile_file).input_file("rules.toml")
            before = rules.read_bytes()

            _, stdout, _ = sort(profile_file, "1\nq\n")

            assert rules.read_bytes() == before
            assert stdout.split("\n\n")[1].splitlines() == [
                _ASKED + "No category has number 1. Type ? for the list."
            ]

    def test_with_no_category_yet_a_question_mark_says_to_add_one(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            _, stdout, _ = sort(profile_file, "?\nq\n")

            listed = stdout.split("\n\n")[1].splitlines()
            assert listed == [_ASKED + "No categories yet: type n to add one"]

    def test_a_word_lists_the_matches_by_their_list_numbers_which_still_pick(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TWO_GROUPS)

            # "o" is in groceries and eating out, not in rent. After the
            # search, 2 is still rent's number, not the second match.
            status, stdout, stderr = sort(profile_file, "o\n2\n7\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            assert stdout.split("\n\n")[1].splitlines() == [
                _ASKED + 'Matches for "o":',
                "  [001] Groceries (groceries)",
                "  [003] Eating out (eating-out)",
            ]
            rules = tomllib.loads(
                load_profile_file(profile_file)
                .input_file("rules.toml")
                .read_text(encoding="utf-8")
            )
            assert [rule["then"] for rule in rules["rule"]] == [{"category": "rent"}]

    def test_a_search_shows_at_most_eight_matches(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            tables = "".join(
                f'\n[category.kind-{n}]\nname = "Kind {n}"\ngroup = "home"\n'
                for n in range(1, 11)
            )
            _write_input(
                profile_file,
                "taxonomy.toml",
                'format = 1\n\n[group.home]\nname = "Home"\ndirection = "expense"\n'
                + tables,
            )

            _, stdout, _ = sort(profile_file, "kind\nq\n")

            listed = stdout.split("\n\n")[1].splitlines()
            assert listed[1:] == [
                *(f"  [{n:03}] Kind {n} (kind-{n})" for n in range(1, 9)),
                "  and 2 more: type more of the word",
            ]

    def test_a_word_no_category_matches_says_so_and_writes_nothing(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            rules = load_profile_file(profile_file).input_file("rules.toml")
            before = rules.read_bytes()

            _, stdout, _ = sort(profile_file, "groceries\n7\nq\n")

            assert rules.read_bytes() == before
            assert stdout.split("\n\n")[1].splitlines() == [
                _ASKED + 'No category matches "groceries".'
            ]


BANK_NAMED = """\
format = 1

[group.dagligvarer]
name = "Dagligvarer"
direction = "expense"

[category.dagligvarer-bager]
name = "Bager"
group = "dagligvarer"

[category.dagligvarer-supermarked]
name = "Supermarked"
group = "dagligvarer"
"""


class SuggestionTests(unittest.TestCase):
    def test_the_category_named_for_the_commonest_bank_label_is_suggested(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", BANK_NAMED)

            _, stdout, _ = sort(profile_file, "q\n")

            first = stdout.split("\n\n")[0].splitlines()
            assert first[-1] == "Suggested: Supermarked (Dagligvarer / Supermarked)"
            assert stdout.split("\n\n")[1].startswith("[Enter] Supermarked  " + _ASKED)

    def test_the_banks_uncategorised_label_suggests_nothing(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(
                profile_file,
                "taxonomy.toml",
                BANK_NAMED + "\n[category.ukategoriseret-ukategoriseret]\n"
                'name = "Ukategoriseret"\ngroup = "dagligvarer"\n',
            )

            # Skip the groceries; the transfer leg carries the bank's label.
            _, stdout, _ = sort(profile_file, "s\nq\n")

            leg = stdout.split("\n\n")[1].splitlines()
            assert leg[0].endswith('"fra lønkonto": 1 transaction, 100.00 DKK in total')
            assert not any(line.startswith("Suggested:") for line in leg)

    def test_enter_accepts_the_suggestion(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", BANK_NAMED)

            sort(profile_file, "\n7\nq\n")

            rules = tomllib.loads(
                load_profile_file(profile_file)
                .input_file("rules.toml")
                .read_text(encoding="utf-8")
            )
            assert [rule["then"] for rule in rules["rule"]] == [
                {"category": "dagligvarer-supermarked"}
            ]


class RefusedAnswerTests(unittest.TestCase):
    def test_an_answer_check_refuses_writes_nothing_and_asks_again(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            rules = load_profile_file(profile_file).input_file("rules.toml")
            before = rules.read_bytes()

            # A category in a group the taxonomy lacks: `check` refuses it all.
            _write_input(
                profile_file,
                "taxonomy.toml",
                'format = 1\n\n[category.groceries]\nname = "Groceries"\n'
                'group = "food"\n',
            )
            saved = _saved(profile_file)

            status, stdout, stderr = sort(profile_file, "t\n7\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            assert rules.read_bytes() == before
            assert _saved(profile_file) == saved
            # No impact can be measured, but the draft still waits for Save.
            assert _section(stdout, "WHAT WOULD CHANGE") == [
                "Not measured: the input files do not load. Save shows why."
            ]
            saving = _section(stdout, "NEXT ACTIONS")
            assert saving[6:8] == ["[7] Save", "[8] Cancel draft (or b)"]
            assert "food" in "\n".join(saving)
            assert saving[-1] == "Nothing was written."
            assert stdout.count('"netto kbh": ') == 2


class MonthTableTests(unittest.TestCase):
    def test_m_shows_each_month_in_columns_with_unknown_in_and_out(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            _, stdout, _ = sort(profile_file, "groceries\n7\nm\nq\n")

            lines = stdout.splitlines()
            start = next(i for i, line in enumerate(lines) if "Month  " in line)
            assert lines[start : start + 2] == [
                _ASKED
                + "Month    Currency    In      Out  Transfer  Unknown in  Unknown out",
                "2026-03  DKK       0.00  -200.00      0.00      150.00      -100.00",
            ]


class AnsweringATransferTests(unittest.TestCase):
    def test_claiming_both_legs_publishes_them_as_one_transfer(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            # Skip the groceries and the salary; claim the two transfer legs.
            status, _, stderr = sort(profile_file, "s\nt\n7\ns\nt\n7\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            types = _types(profile_file)
            assert (types["Til opsparing"], types["Fra lønkonto"]) == (
                "transfer",
                "transfer",
            )


class UnpairedTransferTests(unittest.TestCase):
    def test_a_claimed_group_left_unpaired_is_not_asked_again_and_is_counted(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            # No other account holds a leg the groceries could pair with.
            status, stdout, stderr = sort(profile_file, "t\n7\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            assert stdout.count('"netto kbh": ') == 1
            assert '"fra lønkonto": 1 transaction' in stdout
            assert stdout.endswith(
                "4 transactions are marked as transfer but not paired yet: run "
                "budget review --kind unmatched-transfer (or ambiguous-transfer) "
                "to see why.\n"
            )


class RuleIdTests(unittest.TestCase):
    def test_a_rule_id_already_taken_gets_a_suffix(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            # A hand-written rule already holds the ID; it matches nothing here.
            _write_input(
                profile_file,
                "rules.toml",
                'format = 1\n\n[[rule]]\nid = "r-sort-netto-kbh"\n'
                'when.description_contains = "no such shop"\n'
                'then.category = "groceries"\n',
            )

            status, _, stderr = sort(profile_file, "groceries\n7\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            rules = tomllib.loads(
                load_profile_file(profile_file)
                .input_file("rules.toml")
                .read_text(encoding="utf-8")
            )
            assert [rule["id"] for rule in rules["rule"]] == [
                "r-sort-netto-kbh",
                "r-sort-netto-kbh-2",
            ]
            assert _types(profile_file)["NETTO 1234 KBH"] == "expense"


class UndoTests(unittest.TestCase):
    def test_u_takes_the_last_answers_rule_and_category_back_out(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            rules, taxonomy, publication = _saved(profile_file)

            # A new category for the groceries, saved, then undone.
            status, _, stderr = sort(profile_file, "n\nDagligvarer\nMad\n\n7\nu\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            # Saving published once, and undoing once more.
            assert _saved(profile_file) == (rules, taxonomy, publication + 2)
            assert _types(profile_file)["NETTO 1234 KBH"] == "unknown"

    def test_u_takes_back_each_answer_in_turn_then_says_none_is_left(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            rules, taxonomy, publication = _saved(profile_file)

            # Two answers saved, both undone, then a third undo.
            typed = "groceries\n7\nt\n7\nu\nu\nu\nq\n"
            status, stdout, stderr = sort(profile_file, typed)

            assert (status, stderr) == (EXIT_OK, "")
            assert _saved(profile_file) == (rules, taxonomy, publication + 4)
            assert (_ASKED + "No answer saved this session is left to undo.") in (
                stdout.splitlines()
            ), stdout
            assert check(profile_file)[0] == EXIT_OK

    def test_u_while_another_command_holds_the_lock_writes_nothing(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            held = ExitStack()
            typed = 0

            def lock_before_undo() -> None:
                """Take the lock, as another command would, while `u` is typed."""
                nonlocal typed
                typed += 1
                if typed == 3:
                    held.enter_context(writer_lock(load_profile_file(profile_file)))

            with held:
                status, _, stderr = sort(
                    profile_file, "groceries\n7\nu\nq\n", each_line=lock_before_undo
                )
                answered = _saved(profile_file)

            assert status == EXIT_REFUSED_ENVIRONMENT
            assert "nothing was written" in stderr
            assert _saved(profile_file) == answered
            assert _types(profile_file)["NETTO 1234 KBH"] == "expense"

    def test_u_after_the_files_changed_elsewhere_writes_nothing(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            rules = load_profile_file(profile_file).input_file("rules.toml")
            typed = 0

            def edit_before_undo() -> None:
                """Edit the rules by hand while `u`, the third answer, is typed."""
                nonlocal typed
                typed += 1
                if typed == 3:
                    rules.write_text(rules.read_text("utf-8") + "# mine\n", "utf-8")

            status, stdout, stderr = sort(
                profile_file, "groceries\n7\nu\nq\n", each_line=edit_before_undo
            )

            assert (status, stderr) == (EXIT_OK, "")
            assert (
                f"{_ASKED}{rules} changed since that answer was saved: "
                "nothing was undone."
            ) in stdout.splitlines(), stdout
            assert rules.read_text("utf-8").endswith("# mine\n")
            assert _types(profile_file)["NETTO 1234 KBH"] == "expense"

    def test_u_takes_back_every_rule_one_accept_of_pairs_saved(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _two_pairs(Path(directory))
            rules, taxonomy, publication = _saved(profile_file)

            # Every pair accepted in one save, then undone.
            status, _, stderr = sort(profile_file, "p\na\ny\nu\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            assert _saved(profile_file) == (rules, taxonomy, publication + 2)

    def test_after_each_u_the_group_it_took_back_is_asked_next(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Skip two, sort "til opsparing", go back to "fra lønkonto" and
            # sort it too, then undo both. "fra lønkonto" comes first by text,
            # and was answered last, yet "til opsparing" is what was undone.
            typed = "s\ns\ngroceries\n7\nb\nt\n7\nu\nu\nq\n"
            status, stdout, stderr = sort(profile_file, typed)

            assert (status, stderr) == (EXIT_OK, "")
            shown = [line for line in stdout.splitlines() if line.endswith("in total")]
            # Each undo asks its own group next: "fra lønkonto", then "til opsparing".
            assert shown[-2].endswith(
                '"fra lønkonto": 1 transaction, 100.00 DKK in total'
            ), shown
            assert shown[-1].endswith(
                '"til opsparing": 1 transaction, -100.00 DKK in total'
            ), shown

    def test_u_asks_a_narrowed_groups_rest_again_as_its_rest(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), current=_NETTO_REFUND)
            _write_input(profile_file, "taxonomy.toml", TAXONOMY + _SNACKS)

            # Purchases as Groceries, money out only; the refund left as
            # Snacks; then undo the refund and draft it again.
            typed = "groceries\n3\n2\n7\nsnacks\n7\nu\nsnacks\n8\nq\n"
            _, stdout, _ = sort(profile_file, typed)

            # Drafted again, the refund is still what the purchases' rule left.
            criteria = _sections(stdout, "FUTURE MATCHING CRITERIA")[-1]
            assert criteria[1:3] == [
                "  Account: [default] joint-current",
                "  Direction: [default] incoming",
            ], stdout


class SafeSavingTests(unittest.TestCase):
    def test_an_answer_while_another_command_holds_the_lock_writes_nothing(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            before = _saved(profile_file)

            # Another command holds the lock while the answer is saved.
            with writer_lock(load_profile_file(profile_file)):
                status, _, stderr = sort(profile_file, "groceries\n7\nq\n")

            assert status == EXIT_REFUSED_ENVIRONMENT
            assert "nothing was written" in stderr
            assert _saved(profile_file) == before

    def test_the_lock_is_free_while_a_new_categorys_details_are_asked(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            profile = load_profile_file(profile_file)
            free: list[bool] = []

            def take_the_lock() -> None:
                # Another command, such as `import`, starts while the person types.
                try:
                    with writer_lock(profile):
                        free.append(True)
                except WriterLockHeldError:
                    free.append(False)

            # The new category's name, its new group and that group's direction.
            sort(profile_file, "n\nDagligvarer\nMad\n\n7\nq\n", each_line=take_the_lock)

            assert free[1:4] == [True, True, True]
            assert _types(profile_file)["NETTO 1234 KBH"] == "expense"

    def test_an_answer_whose_publication_is_refused_puts_the_files_back(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            # `check` accepts another currency; Gold refuses to publish Silver's
            # money under it until Silver is rebuilt.
            accounts = load_profile_file(profile_file).accounts_file
            accounts.write_text(
                ACCOUNTS.replace('currency = "DKK"', 'currency = "EUR"', 1),
                encoding="utf-8",
            )
            before = _saved(profile_file)

            status, stdout, stderr = sort(profile_file, "groceries\n7\nq\n")

            assert status == EXIT_REFUSED_ENVIRONMENT
            assert "budget rebuild --from silver" in stderr
            assert stdout.endswith("Nothing was written.\n")
            assert _saved(profile_file) == before

    def test_a_failure_after_gold_published_keeps_the_answer_and_says_so(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            sort(profile_file, "groceries\n7\nq\n")
            _refuse_deleting_gold_results(profile_file)
            rules_before, _, publication = _saved(profile_file)

            # The next group is the savings leg; Gold commits it, then fails
            # deleting the results it no longer retains.
            status, stdout, stderr = sort(profile_file, "t\n7\nq\n")

            rules_after, _, current = _saved(profile_file)
            assert current == publication + 1
            assert rules_before is not None
            assert rules_after is not None
            assert rules_after.startswith(rules_before)
            assert b"then.transfer_claim = true" in rules_after[len(rules_before) :]
            assert status == EXIT_REFUSED_ENVIRONMENT
            assert "Nothing was written." not in stdout
            assert stderr.startswith(
                f"budget: the answer was published as publication {current}, "
                "and its rule is kept, but then: "
            ), stderr

    def test_an_interrupt_after_gold_published_keeps_the_answer_and_says_so(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            publication = _saved(profile_file)[2]

            # Ctrl-C lands just after the commit, while old results are deleted.
            with mock.patch(
                "budget.gold.store._cleanup_after_move", side_effect=KeyboardInterrupt
            ):
                status, _, stderr = sort(profile_file, "groceries\n7\nq\n")

            assert status == EXIT_REFUSED_ENVIRONMENT
            assert stderr.startswith(
                f"budget: the answer was published as publication {publication + 1}, "
                "and its rule is kept, but then: interrupted"
            ), stderr
            assert _saved(profile_file)[2] == publication + 1
            assert _types(profile_file)["NETTO 1234 KBH"] == "expense"

    def test_an_interrupt_before_gold_published_puts_the_files_back(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            before = _saved(profile_file)

            # Ctrl-C lands after the files are written, while they are checked.
            with mock.patch("budget.checking.check", side_effect=KeyboardInterrupt):
                status, _, stderr = sort(profile_file, "groceries\n7\nq\n")

            assert (status, stderr) == (
                EXIT_INTERRUPTED,
                "budget: sorting stopped; every answer saved so far is kept.\n",
            )
            assert _saved(profile_file) == before

    def test_a_rules_file_that_cannot_be_written_leaves_the_taxonomy_as_it_was(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            rules = load_profile_file(profile_file).input_file("rules.toml")
            rules.write_text("format = 1\n", encoding="utf-8")
            before = _saved(profile_file)
            # `n` writes the taxonomy first; the rules file refuses the second write.
            rules.chmod(stat.S_IREAD)
            try:
                status, _, stderr = sort(profile_file, "n\nDagligvarer\nMad\n\n7\nq\n")
            finally:
                rules.chmod(stat.S_IREAD | stat.S_IWRITE)

            assert status == EXIT_REFUSED_ENVIRONMENT
            assert stderr.startswith(f"budget: {rules} could not be written: "), stderr
            assert stderr.rstrip().endswith("nothing was written")
            assert _saved(profile_file) == before

    def test_a_file_that_cannot_be_put_back_is_named_with_how_to_recover(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            profile = load_profile_file(profile_file)
            rules = profile.input_file("rules.toml")
            rules.write_text("format = 1\n", encoding="utf-8")
            publication = _saved(profile_file)[2]
            rules.chmod(stat.S_IREAD)
            # The disk refuses the taxonomy's old bytes too.
            refused = OSError(errno.EIO, "Input/output error")
            try:
                with mock.patch.object(Path, "write_bytes", side_effect=refused):
                    status, _, stderr = sort(
                        profile_file, "n\nDagligvarer\nMad\n\n7\nq\n"
                    )
            finally:
                rules.chmod(stat.S_IREAD | stat.S_IWRITE)

            assert status == EXIT_REFUSED_ENVIRONMENT
            assert stderr == (
                f"budget: {rules} could not be written: Permission denied; "
                f"{profile.input_file('taxonomy.toml')} could not be put back, so "
                "it may hold part of the answer, though nothing was published: "
                "undo that part by hand, then run `budget check`\n"
            )
            assert _saved(profile_file)[2] == publication


class AnsweringANewCategoryTests(unittest.TestCase):
    def test_a_new_category_in_a_new_group_is_added_and_classifies_the_group(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            # Name, then a group not yet in the taxonomy, then Enter for the
            # direction the group's negative sum suggests.
            status, _, stderr = sort(profile_file, "n\nDagligvarer\nMad\n\n7\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            taxonomy = tomllib.loads(
                load_profile_file(profile_file)
                .input_file("taxonomy.toml")
                .read_text(encoding="utf-8")
            )
            assert taxonomy == {
                "format": 1,
                "group": {"mad": {"name": "Mad", "direction": "expense"}},
                "category": {"dagligvarer": {"name": "Dagligvarer", "group": "mad"}},
            }
            assert _types(profile_file)["NETTO 1234 KBH"] == "expense"

    def test_b_at_the_name_goes_back_to_the_group_writing_nothing(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            before = _saved(profile_file)

            status, stdout, stderr = sort(profile_file, "n\nb\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            assert _ASKED + "  name (b back): " in stdout, stdout
            shown = [line for line in stdout.splitlines() if line.endswith("in total")]
            assert len(shown) == 2, stdout
            assert all(
                line.endswith('"netto kbh": 4 transactions, -200.00 DKK in total')
                for line in shown
            ), shown
            assert "NEXT ACTIONS" not in stdout
            assert _saved(profile_file) == before

    def test_b_at_the_group_or_direction_asks_the_question_before_again(
        self,
    ) -> None:
        cases = (
            # Back from the group to the name, which is typed again.
            "n\nSnacks\nb\nNosh\nMad\n\n7\nq\n",
            # Back from the direction to the group, which is typed again.
            "n\nNosh\nDrinks\nb\nMad\n\n7\nq\n",
        )
        for typed in cases:
            with self.subTest(typed=typed), TemporaryDirectory() as directory:
                profile_file = _sortable(Path(directory))

                status, stdout, stderr = sort(profile_file, typed)

                assert (status, stderr) == (EXIT_OK, "")
                # Each question names the key that goes back.
                assert "  group (b back): " in stdout, stdout
                assert "  direction [expense] (b back): " in stdout, stdout
                taxonomy = tomllib.loads(
                    load_profile_file(profile_file)
                    .input_file("taxonomy.toml")
                    .read_text(encoding="utf-8")
                )
                assert taxonomy == {
                    "format": 1,
                    "group": {"mad": {"name": "Mad", "direction": "expense"}},
                    "category": {"nosh": {"name": "Nosh", "group": "mad"}},
                }


class AnsweringANewCategoryInAnExistingGroupTests(unittest.TestCase):
    def test_n_into_an_existing_group_typed_by_its_name_adds_no_group(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(
                profile_file,
                "taxonomy.toml",
                TWO_GROUPS.replace('name = "Food"', 'name = "Mad"'),
            )

            # The group's ID is "food"; the person types its name, in any case.
            status, _, stderr = sort(profile_file, "n\nSnacks\nmAD\n7\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            taxonomy = tomllib.loads(
                load_profile_file(profile_file)
                .input_file("taxonomy.toml")
                .read_text(encoding="utf-8")
            )
            assert list(taxonomy["group"]) == ["food", "home"]
            assert taxonomy["category"]["snacks"] == {"name": "Snacks", "group": "food"}


class AnsweringACategoryTests(unittest.TestCase):
    def test_a_category_id_classifies_the_whole_group_and_publishes_it(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            status, _, stderr = sort(profile_file, "groceries\n7\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            assert _types(profile_file) == {
                "NETTO 1234 KBH": "expense",
                "NETTO 5678 KBH": "expense",
                "Netto 91 KBH": "expense",
                "NETTO 2 KBH": "expense",
                "Til opsparing": "unknown",
                "Løn marts 2026": "unknown",
                "Fra lønkonto": "unknown",
            }

    def test_the_rule_tests_the_groups_normalised_text_not_a_regex(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            sort(profile_file, "groceries\n7\nq\n")

            rules = tomllib.loads(
                load_profile_file(profile_file)
                .input_file("rules.toml")
                .read_text(encoding="utf-8")
            )
            assert [rule["when"] for rule in rules["rule"]] == [
                {"description_normalised": "netto kbh"}
            ]

    def test_a_group_whose_fold_changes_length_is_classified_by_one_answer(
        self,
    ) -> None:
        # "ß" folds to "ss", so the text grows as it is folded.
        street = (
            ("02.03.2026", "STRAßE 12", "-10,00"),
            ("03.03.2026", "Straße 7", "-12,00"),
        )
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), current=street, savings=())
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            _, stdout, _ = sort(profile_file, "groceries\n7\n")

            types = _types(profile_file)
            assert (types["STRAßE 12"], types["Straße 7"]) == ("expense", "expense")
            assert stdout.count('"strasse": ') == 1

    def test_each_answer_shows_one_progress_line_with_unknown_in_and_out(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            _, stdout, _ = sort(profile_file, "groceries\n7\nq\n")

            # 4 of the 7 are groceries; the salary and both transfer legs are
            # left, 50.00 + 100.00 in and 100.00 out, never netted.
            # The answer's impact comes first, then Save and the one progress line.
            progress = _section(stdout, "NEXT ACTIONS")[-1]
            assert progress == (
                _ACTION + "Sorted 4 of 7 (57%), 3 unknown left: "
                "in 150.00 DKK, out -100.00 DKK"
            )


class ImpactTests(unittest.TestCase):
    def test_an_answer_shows_what_it_changes_now_before_saving(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            _, stdout, _ = sort(profile_file, "groceries\n7\nq\n")

            # The 4 groceries were unknown; the other 3 stay as they were. What
            # it matches in future is left to the criteria above.
            impact = _section(stdout, "WHAT WOULD CHANGE")
            assert impact == [
                "Newly sorted 4, sorted differently 0, made unknown 0, unchanged 3",
                "Money affected: in 0.00 DKK, out -200.00 DKK",
                (
                    "Direct matches: the rule would match 4 transactions directly: "
                    "4 in this group and 0 elsewhere."
                ),
            ]

    def test_inputs_changed_since_publishing_refuse_the_answer_and_name_rebuild(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _write_input(
                profile_file,
                "rules.toml",
                'format = 1\n\n[[rule]]\nid = "r-hand-savings"\n'
                'when.description_contains = "til opsparing"\n'
                'then.category = "groceries"\n',
            )
            _republish(profile_file)
            # By hand, with no rebuild: the published expense has lost its rule.
            _write_input(profile_file, "rules.toml", "format = 1\n")
            before = _saved(profile_file)

            status, _, stderr = sort(profile_file, "groceries\n7\nq\n")

            assert status == EXIT_REFUSED_ENVIRONMENT
            assert "run `budget rebuild`" in stderr
            assert _saved(profile_file) == before

    def test_a_claim_left_waiting_for_its_other_leg_is_counted_as_waiting(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            # No other account holds a leg the groceries could pair with.
            _, stdout, _ = sort(profile_file, "t\n7\nq\n")

            impact = _section(stdout, "WHAT WOULD CHANGE")[0:2]
            assert impact == [
                "Newly sorted 0, sorted differently 0, made unknown 0, unchanged 3",
                "Marked as transfer, waiting for the other leg: 4",
            ]

    def test_claiming_the_second_leg_newly_sorts_both_without_asking(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            # Claim "fra lønkonto", then "til opsparing", its other leg.
            _, stdout, _ = sort(profile_file, "s\nt\n7\ns\nt\n7\nq\n")

            counts = [line for line in stdout.splitlines() if "Newly sorted" in line]
            assert counts[-1].endswith(
                "Newly sorted 2, sorted differently 0, made unknown 0, unchanged 5"
            )
            assert _CONFIRM not in stdout


# A hand-written rule that already sorts one grocery as an adjustment, below
# the priority a sorted answer's rule takes.
_ADJUSTMENT_RULE = (
    'format = 1\n\n[[rule]]\nid = "r-hand-netto-2"\npriority = -1\n'
    'when.description_contains = "netto 2 kbh"\nthen.adjustment = "store credit"\n'
)
# The question an answer that changes sorted transactions asks before saving.
_CONFIRM = "[y] save  [l] list every change  [b] back  [n] cancel: "
# The heading over the changes a draft makes to transactions already sorted.
_SORTED_CHANGES = "ALREADY-SORTED TRANSACTIONS THAT WOULD CHANGE"
# The heading over each page of [6] Inspect direct and changed rows.
_INSPECTED = "ALL MATCHES AND CLASSIFICATION CHANGES"


def _republish(profile_file: Path) -> None:
    """Publish Gold again from the household's input files as they are now."""
    with writer_lock(load_profile_file(profile_file)) as lock:
        rebuild_from_gold(lock, now=_NOW)


# Two hand-written rules at the same priority that disagree about the groceries.
_CONFLICTING_RULES = (
    'format = 1\n\n[[rule]]\nid = "r-hand-a"\n'
    'when.description_contains = "netto"\nthen.category = "groceries"\n\n'
    '[[rule]]\nid = "r-hand-b"\n'
    'when.description_contains = "kbh"\nthen.category = "snacks"\n'
)
_SNACKS = '\n[category.snacks]\nname = "Snacks"\ngroup = "food"\n'


class DraftTests(unittest.TestCase):
    def test_an_answer_waits_for_save_and_cancel_writes_nothing(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            before = _saved(profile_file)

            # Groceries for "netto kbh", cancel, then quit at the same group.
            status, stdout, stderr = sort(profile_file, "groceries\n8\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            lines = stdout.splitlines()
            assert "NEXT ACTIONS" in lines, stdout
            actions = lines.index("NEXT ACTIONS")
            assert lines[actions : actions + 10] == [
                "NEXT ACTIONS",
                "[1] Change text match",
                "[2] Change account",
                "[3] Change direction",
                "[4] Change outcome",
                "[5] Change priority",
                "[6] Inspect direct and changed rows",
                "[7] Save",
                "[8] Cancel draft (or b)",
                _ACTION + "Nothing was written.",
            ]
            assert _saved(profile_file) == before
            assert lines[actions + 11].startswith('"netto kbh": 4 transactions')

    def test_b_at_the_actions_goes_back_to_the_group_writing_nothing(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            before = _saved(profile_file)

            status, stdout, stderr = sort(profile_file, "groceries\nb\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            lines = stdout.splitlines()
            assert _ACTION + "Nothing was written." in lines, stdout
            back = lines.index(_ACTION + "Nothing was written.")
            assert lines[back + 2].startswith('"netto kbh": 4 transactions')
            assert _saved(profile_file) == before

    def test_an_action_the_draft_does_not_offer_names_the_ones_it_does(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            _, stdout, _ = sort(profile_file, "groceries\n9\n8\nq\n")

            assert _section(stdout, "NEXT ACTIONS") == [
                "[1] Change text match",
                "[2] Change account",
                "[3] Change direction",
                "[4] Change outcome",
                "[5] Change priority",
                "[6] Inspect direct and changed rows",
                "[7] Save",
                "[8] Cancel draft (or b)",
                _ACTION + "Enter 1-8 or b.",
                _ACTION + "Nothing was written.",
            ]

    def test_a_transfer_drafts_outcome_says_it_waits_for_the_other_leg(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            _, stdout, _ = sort(profile_file, "t\n8\nq\n")

            assert _section(stdout, "FUTURE MATCHING CRITERIA")[3] == (
                "  Outcome: [chosen] Transfer claim "
                "(paired only when its other leg is found)"
            )

    def test_a_draft_shows_its_future_matching_criteria_before_its_impact(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            _, stdout, _ = sort(profile_file, "groceries\n8\nq\n")

            # Only the outcome was chosen; the rest is what the group offers.
            lines = stdout.splitlines()
            assert "FUTURE MATCHING CRITERIA" in lines, stdout
            criteria = lines.index("FUTURE MATCHING CRITERIA")
            assert lines[criteria : criteria + 7] == [
                "FUTURE MATCHING CRITERIA",
                '  Text: [default] normalised "netto kbh"',
                "  Account: [default] any account",
                "  Direction: [default] both directions",
                "  Outcome: [chosen] Category: Groceries",
                "  Priority: [default] 0",
                "",
            ]
            assert lines[criteria + 7] == "WHAT WOULD CHANGE"


def _whens(profile_file: Path) -> list[dict[str, object]]:
    """Each rule's `when` table, in the order `rules.toml` holds them."""
    rules = load_profile_file(profile_file).input_file("rules.toml")
    return [rule["when"] for rule in tomllib.loads(rules.read_text("utf-8"))["rule"]]


class TextMatchTests(unittest.TestCase):
    def test_a_draft_can_match_descriptions_containing_text_of_ones_own(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Change text match, contains, "n", then save.
            _, stdout, _ = sort(profile_file, "groceries\n1\n2\nn\n7\nq\n")

            criteria = _sections(stdout, "FUTURE MATCHING CRITERIA")
            assert criteria[-1][0] == (
                '  Text: [changed; was normalised "netto kbh"] contains "n"'
            )
            # Every description holds an "n", so the draft now sorts all 7.
            impact = _sections(stdout, "WHAT WOULD CHANGE")[-1]
            assert impact[0] == (
                "Newly sorted 7, sorted differently 0, made unknown 0, unchanged 0"
            )
            assert _whens(profile_file) == [{"description_contains": "n"}]

    def test_a_draft_says_how_many_it_matches_in_its_group_and_elsewhere(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Contains "n", then cancel the draft.
            _, stdout, _ = sort(profile_file, "groceries\n1\n2\nn\n8\nq\n")

            # The 4 Netto rows are the group; the other 3 hold an "n" too.
            impact = _sections(stdout, "WHAT WOULD CHANGE")[-1]
            assert (
                "Direct matches: the rule would match 7 transactions directly: "
                "4 in this group and 3 elsewhere."
            ) in impact

    def test_text_matching_none_of_the_group_cannot_apply_and_names_text_match(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Contains "zzz", which no description holds, then cancel.
            _, stdout, _ = sort(profile_file, "groceries\n1\n2\nzzz\n8\nq\n")

            assert (
                "CANNOT APPLY: This answer sorts none of them: its text matches "
                "none of this group. Change it with [1] Change text match, or "
                "cancel the draft."
            ) in stdout.splitlines()

    def test_going_back_from_text_match_leaves_the_draft_as_it_was(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Back from typing contains text, then back from the strategies.
            _, stdout, _ = sort(profile_file, "groceries\n1\n2\nb\n1\n6\n8\nq\n")

            texts = [each[0] for each in _sections(stdout, "FUTURE MATCHING CRITERIA")]
            assert texts == ['  Text: [default] normalised "netto kbh"'] * 3
            assert "[6] Back without changing text (or b)" in _section(
                stdout, "MATCH TEXT"
            )

    def test_text_changed_back_to_the_groups_own_is_marked_chosen(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Contains "n", then normalised again, keeping its suggestion.
            _, stdout, _ = sort(profile_file, "groceries\n1\n2\nn\n1\n5\n\n8\nq\n")

            texts = [each[0] for each in _sections(stdout, "FUTURE MATCHING CRITERIA")]
            assert texts[-1] == '  Text: [chosen] normalised "netto kbh"'

    def test_a_numbers_only_group_cannot_be_matched_by_normalised_text(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), current=_REFERENCES, savings=())
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Normalised, refused, then back without changing the text.
            _, stdout, _ = sort(profile_file, "groceries\n1\n5\n6\n8\nq\n")

            strategies = _section(stdout, "MATCH TEXT")
            assert strategies[1:6] == [
                "[1] Exact whole description [current]",
                "[2] Contains text",
                "[3] Starts with text",
                "[4] Regular expression",
                "[5] Normalised description [unavailable here]",
            ]
            assert (
                "Text strategy: That strategy is unavailable for this draft: "
                "normalising removes every letter of this description."
            ) in stdout.splitlines()

    def test_the_drafts_own_strategy_suggests_its_current_text(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Contains "kbh", then contains again, keeping its suggestion.
            _, stdout, _ = sort(profile_file, "groceries\n1\n2\nkbh\n1\n2\n\n8\nq\n")

            texts = [each[0] for each in _sections(stdout, "FUTURE MATCHING CRITERIA")]
            assert texts[-1] == (
                '  Text: [changed; was normalised "netto kbh"] contains "kbh"'
            )

    def test_a_regex_starts_empty_and_empty_text_is_asked_again(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Regex, Enter with no suggestion to keep, then a pattern.
            _, stdout, _ = sort(profile_file, "groceries\n1\n4\n\nkbh$\n7\nq\n")

            assert "  Suggestion: none" in stdout.splitlines()
            assert (
                _TEXT_ASKED + "Invalid match: enter at least one character"
            ) in stdout.splitlines()
            assert _whens(profile_file) == [{"description_regex": "kbh$"}]

    def test_an_invalid_regex_is_explained_and_asked_again(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # A regex missing its closing bracket, then one that compiles.
            _, stdout, _ = sort(profile_file, "groceries\n1\n4\n[netto\n^netto\n7\nq\n")

            assert (
                _TEXT_ASKED + "Invalid match: unterminated character set at "
                "position 0; check the regular-expression syntax and try again"
            ) in stdout.splitlines()
            assert _whens(profile_file) == [{"description_regex": "^netto"}]

    def test_each_text_strategy_sorts_the_descriptions_it_matches(self) -> None:
        # Exact keeps the suggestion, the first example's whole description, or
        # types another in a different case; normalised keeps the group's key;
        # the others type their own text, matched ignoring case.
        netto = {"NETTO 1234 KBH", "NETTO 5678 KBH", "Netto 91 KBH", "NETTO 2 KBH"}
        cases = (
            ("1", "", {"NETTO 1234 KBH"}),
            ("1", "netto 91 kbh", {"Netto 91 KBH"}),
            ("3", "netto 5", {"NETTO 5678 KBH"}),
            ("4", "^netto [12]", {"NETTO 1234 KBH", "NETTO 2 KBH"}),
            ("5", "", netto),
        )
        for strategy, typed, expected in cases:
            with (
                self.subTest(strategy=strategy, typed=typed),
                TemporaryDirectory() as directory,
            ):
                profile_file = _sortable(Path(directory))
                _write_input(profile_file, "taxonomy.toml", TAXONOMY)

                sort(profile_file, f"groceries\n1\n{strategy}\n{typed}\n7\nq\n")

                types = _types(profile_file)
                assert {text for text, kind in types.items() if kind == "expense"} == (
                    expected
                )


# A Netto purchase from savings: the Netto group spans both accounts.
_NETTO_FROM_SAVINGS: tuple[Row, ...] = (
    *SAVINGS_ROWS,
    ("07.03.2026", "NETTO 3 KBH", "-30,00"),
)


# A Netto refund: money in among the Netto purchases.
_NETTO_REFUND: tuple[Row, ...] = (
    *CURRENT_ROWS,
    ("11.03.2026", "NETTO 7 KBH", "15,00"),
)


class FilterTests(unittest.TestCase):
    def test_a_draft_can_match_one_account_only(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), savings=_NETTO_FROM_SAVINGS)
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Change account to the savings account, then save.
            _, stdout, _ = sort(profile_file, "groceries\n2\n3\n7\nq\n")

            assert _section(stdout, "ACCOUNT FILTER · page 1/1")[:4] == [
                "[1] Any account [current]",
                "[2] joint-current",
                "[3] joint-savings",
                "Navigation: a number; n next; p previous; b back",
            ]
            criteria = _sections(stdout, "FUTURE MATCHING CRITERIA")[-1]
            assert criteria[1] == (
                "  Account: [changed; was any account] joint-savings"
            )
            assert _whens(profile_file) == [
                {"description_normalised": "netto kbh", "account": "joint-savings"}
            ]
            assert _types(profile_file)["NETTO 3 KBH"] == "expense"
            assert _types(profile_file)["NETTO 2 KBH"] == "unknown"

    def test_a_draft_can_match_money_in_only(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), current=_NETTO_REFUND)
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Change direction to incoming only, then save.
            _, stdout, _ = sort(profile_file, "groceries\n3\n3\n7\nq\n")

            assert _section(stdout, "DIRECTION FILTER")[:4] == [
                "[1] Both directions [current]",
                "[2] Outgoing only",
                "[3] Incoming only",
                "[4] Back (or b)",
            ]
            criteria = _sections(stdout, "FUTURE MATCHING CRITERIA")[-1]
            assert criteria[2] == (
                "  Direction: [changed; was both directions] incoming"
            )
            assert _whens(profile_file) == [
                {"description_normalised": "netto kbh", "amount_sign": "positive"}
            ]
            # Money in to an expense category is a refund.
            types = _types(profile_file)
            assert (types["NETTO 7 KBH"], types["NETTO 2 KBH"]) == (
                "refund",
                "unknown",
            )

    def test_the_rest_of_a_narrowed_group_starts_from_the_filters_it_shares(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), current=_NETTO_REFUND)
            _write_input(profile_file, "taxonomy.toml", TAXONOMY + _SNACKS)

            # Purchases as Groceries, money out only; then the refund as Snacks.
            _, stdout, _ = sort(profile_file, "groceries\n3\n2\n7\nsnacks\n7\nq\n")

            # The refund alone is money in, on one account: its rule says so,
            # and leaves the purchases just sorted as they are.
            criteria = _sections(stdout, "FUTURE MATCHING CRITERIA")[-1]
            assert criteria[1:3] == [
                "  Account: [default] joint-current",
                "  Direction: [default] incoming",
            ]
            types = _types(profile_file)
            assert (types["NETTO 7 KBH"], types["NETTO 2 KBH"]) == (
                "refund",
                "expense",
            )

    def test_going_back_from_any_menu_leaves_the_draft_as_it_was(self) -> None:
        # Each menu's Back, some after an entry it does not offer.
        cases = (
            ("2\nx\nb\n", "Account: Enter 1-2, n, p or b."),
            ("3\n9\n4\n", "Direction: Enter 1-4 or b."),
            ("4\n9\n3\n", "Outcome: Enter 1-3 or b."),
            ("4\n1\nb\n", None),
            # `b` goes back from a numbered menu as its Back number does.
            ("1\nb\n", None),
            ("3\nb\n", None),
            ("4\nb\n", None),
        )
        for typed, refusal in cases:
            with (
                self.subTest(typed=typed),
                TemporaryDirectory() as directory,
            ):
                profile_file = _sortable(Path(directory))
                _write_input(profile_file, "taxonomy.toml", TAXONOMY)
                before = _saved(profile_file)

                _, stdout, _ = sort(profile_file, f"groceries\n{typed}8\nq\n")

                shown = _sections(stdout, "FUTURE MATCHING CRITERIA")
                assert len(shown) == 2
                assert shown[1] == shown[0]
                assert refusal is None or refusal in stdout.splitlines()
                assert _saved(profile_file) == before

    def test_a_filter_matching_none_of_the_group_cannot_apply_and_names_filters(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Incoming only, though every Netto row is money out, then cancel.
            _, stdout, _ = sort(profile_file, "groceries\n3\n3\n8\nq\n")

            assert (
                "CANNOT APPLY: This answer sorts none of them: its criteria match "
                "none of this group. Change the text, account or direction with "
                "[1]-[3], or cancel the draft."
            ) in stdout.splitlines()

    def test_the_rest_of_a_narrowed_group_is_asked_next(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), current=_NETTO_REFUND)
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Sort only the Netto purchases, leaving the refund, then quit.
            _, stdout, _ = sort(profile_file, "groceries\n3\n2\n7\nq\n")

            # The refund is asked before "fra lønkonto", which comes first by
            # size, then by text, among the groups of one.
            shown = [line for line in stdout.splitlines() if line.endswith("in total")]
            assert shown[1].endswith('"netto kbh": 1 transaction, 15.00 DKK in total')


class OutcomeTests(unittest.TestCase):
    def test_a_drafts_category_can_be_changed(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY + _SNACKS)

            # Change outcome, assign a category, pick Snacks, then save.
            _, stdout, _ = sort(profile_file, "groceries\n4\n1\n2\n7\nq\n")

            assert _section(stdout, "WHAT SHOULD THIS RULE DO?")[:3] == [
                "[1] Assign a category [current]",
                "[2] Treat as a transfer between accounts",
                "[3] Back (or b)",
            ]
            assert _section(stdout, "OUTCOME · page 1/1")[:3] == [
                "[1] Category: Groceries [current]",
                "[2] Category: Snacks",
                "Navigation: a number; n next; p previous; b back",
            ]
            criteria = _sections(stdout, "FUTURE MATCHING CRITERIA")[-1]
            assert criteria[3] == (
                "  Outcome: [changed; was Category: Groceries] Category: Snacks"
            )
            rules = load_profile_file(profile_file).input_file("rules.toml")
            then = tomllib.loads(rules.read_text("utf-8"))["rule"][0]["then"]
            assert then == {"category": "snacks"}

    def test_categories_past_the_first_six_are_on_the_next_page(self) -> None:
        # Groceries, then food-1 to food-6: seven categories, so two pages.
        more = "".join(
            f'\n[category.food-{n}]\nname = "Food {n}"\ngroup = "food"\n'
            for n in range(1, 7)
        )
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY + more)

            # Change outcome, assign a category, next page, its first, save.
            _, stdout, _ = sort(profile_file, "groceries\n4\n1\nn\n1\n7\nq\n")

            assert _section(stdout, "OUTCOME · page 1/2")[5] == "[6] Category: Food 5"
            assert _section(stdout, "OUTCOME · page 2/2")[0] == ("[1] Category: Food 6")
            rules = load_profile_file(profile_file).input_file("rules.toml")
            then = tomllib.loads(rules.read_text("utf-8"))["rule"][0]["then"]
            assert then == {"category": "food-6"}

    def test_a_new_category_is_offered_again_when_the_outcome_changes(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # A new category, then change outcome and pick it again; save.
            typed = "n\nDagligvarer\nfood\n4\n1\n1\n7\nq\n"
            _, stdout, _ = sort(profile_file, typed)

            assert _section(stdout, "OUTCOME · page 1/1")[:2] == [
                "[1] Category: Dagligvarer [current]",
                "[2] Category: Groceries",
            ]
            criteria = _sections(stdout, "FUTURE MATCHING CRITERIA")[-1]
            assert criteria[3] == "  Outcome: [chosen] Category: Dagligvarer"
            taxonomy = load_profile_file(profile_file).input_file("taxonomy.toml")
            assert (
                "dagligvarer" in tomllib.loads(taxonomy.read_text("utf-8"))["category"]
            )

    def test_paging_stops_at_the_first_and_last_page(self) -> None:
        more = "".join(
            f'\n[category.food-{n}]\nname = "Food {n}"\ngroup = "food"\n'
            for n in range(1, 7)
        )
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY + more)

            # Previous on the first page, next twice, then back out and cancel.
            typed = "groceries\n4\n1\np\nn\nn\nb\n8\nq\n"
            _, stdout, _ = sort(profile_file, typed)

            pages = [
                line.removeprefix("Outcome: ")
                for line in stdout.splitlines()
                if "OUTCOME · page" in line
            ]
            assert pages == [
                "OUTCOME · page 1/2",
                "OUTCOME · page 1/2",
                "OUTCOME · page 2/2",
                "OUTCOME · page 2/2",
            ]

    def test_a_draft_can_become_a_transfer_claim(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Change outcome to a transfer, then save.
            _, stdout, _ = sort(profile_file, "groceries\n4\n2\n7\nq\n")

            assert (
                "Outcome: This creates a transfer claim. It remains unresolved "
                "until the classifier finds the matching transaction on the "
                "other account."
            ) in stdout.splitlines()
            criteria = _sections(stdout, "FUTURE MATCHING CRITERIA")[-1]
            assert criteria[3] == (
                "  Outcome: [changed; was Category: Groceries] Transfer claim "
                "(paired only when its other leg is found)"
            )
            rules = load_profile_file(profile_file).input_file("rules.toml")
            then = tomllib.loads(rules.read_text("utf-8"))["rule"][0]["then"]
            assert then == {"transfer_claim": True}


class PriorityTests(unittest.TestCase):
    def test_a_draft_with_no_rule_to_rank_against_takes_an_exact_priority(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Change priority: no other rule matches, so type one; then save.
            _, stdout, _ = sort(profile_file, "groceries\n5\n5\n7\nq\n")

            assert "Current priority: 0" in stdout.splitlines()
            criteria = _sections(stdout, "FUTURE MATCHING CRITERIA")[-1]
            assert criteria[4] == "  Priority: [changed; was 0] 5"
            rules = load_profile_file(profile_file).input_file("rules.toml")
            assert tomllib.loads(rules.read_text("utf-8"))["rule"][0]["priority"] == 5

    def test_a_draft_can_rank_just_above_a_rule_it_overlaps(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY + _SNACKS)
            _write_input(profile_file, "rules.toml", _CONFLICTING_RULES)
            _republish(profile_file)

            # Change priority, rank against r-hand-a, just above it; save.
            _, stdout, _ = sort(profile_file, "groceries\n5\n1\n3\n7\nq\n")

            assert _section(stdout, "RELEVANT RULES · page 1/1")[:7] == [
                "[1] r-hand-a · priority 0",
                '  Conditions: when.description_contains = "netto"',
                "  Overlap: 4 matching rows overall; 4 matching rows selected",
                "[2] r-hand-b · priority 0",
                '  Conditions: when.description_contains = "kbh"',
                "  Overlap: 4 matching rows overall; 4 matching rows selected",
                "Navigation: a number; x exact priority; n next; p previous; b back",
            ]
            relative = _section(stdout, "Priority relative to r-hand-a (currently 0)")
            assert relative[:5] == [
                "[1] Below: -10",
                "[2] Same: 0 [current]",
                "[3] Above: 1",
                "[4] Enter exact integer",
                "[5] Back (or b)",
            ]
            # Above both disagreeing rules, the draft's rule decides the group.
            assert _types(profile_file)["NETTO 2 KBH"] == "expense"
            rules = load_profile_file(profile_file).input_file("rules.toml")
            assert tomllib.loads(rules.read_text("utf-8"))["rule"][2]["priority"] == 1

    def test_a_rule_cards_amount_is_quoted_as_rules_toml_needs(self) -> None:
        big = (
            'format = 1\n\n[[rule]]\nid = "r-hand-big"\n'
            'when.description_contains = "netto"\nwhen.amount_max = "-60.00"\n'
            'then.category = "groceries"\n'
        )
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _write_input(profile_file, "rules.toml", big)
            _republish(profile_file)

            # The biggest purchase is sorted; answer the rest, rank, go back.
            _, stdout, _ = sort(profile_file, "groceries\n5\nb\n8\nq\n")

            assert _section(stdout, "RELEVANT RULES · page 1/1")[1] == (
                '  Conditions: when.description_contains = "netto"; '
                'when.amount_max = "-60.00"'
            )

    def test_each_priority_choice_writes_its_priority_or_none(self) -> None:
        # Against r-hand-a at 0: below, exact from its list, exact from the
        # relative menu after a word that is no integer; then Back from the
        # relative menu, from the rule cards and from the exact prompt, and
        # Enter at the exact prompt, which keeps the current priority.
        cases = (
            ("1\n1\n", -10),
            ("x\n7\n", 7),
            ("1\n4\nhigh\n3\n", 3),
            ("1\n5\n", None),
            ("b\n", None),
            ("x\nb\n", None),
            ("x\n\n", 0),
        )
        for typed, priority in cases:
            with (
                self.subTest(typed=typed),
                TemporaryDirectory() as directory,
            ):
                profile_file = _sortable(Path(directory))
                _write_input(profile_file, "taxonomy.toml", TAXONOMY + _SNACKS)
                _write_input(profile_file, "rules.toml", _CONFLICTING_RULES)
                _republish(profile_file)

                _, stdout, _ = sort(profile_file, f"groceries\n5\n{typed}8\nq\n")

                criteria = _sections(stdout, "FUTURE MATCHING CRITERIA")[-1]
                # Keeping 0 explicitly marks it chosen; Back leaves the default.
                expected = {
                    None: "  Priority: [default] 0",
                    0: "  Priority: [chosen] 0",
                }.get(priority, f"  Priority: [changed; was 0] {priority}")
                assert criteria[4] == expected
                refused = "Priority must be an integer, or b for Back."
                assert ("high" in typed) == (refused in stdout)


class IneffectiveAnswerTests(unittest.TestCase):
    def test_a_draft_that_sorts_none_of_the_group_says_why_and_cannot_be_saved(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY + _SNACKS)
            _write_input(profile_file, "rules.toml", _CONFLICTING_RULES)
            _republish(profile_file)
            before = _saved(profile_file)

            # Save, as one might before reading why, then cancel the draft.
            status, stdout, stderr = sort(profile_file, "groceries\n7\n8\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            assert (
                "CANNOT APPLY: This answer sorts none of them: rules r-hand-a, "
                "r-hand-b and r-sort-netto-kbh would match them at priority 0 and "
                "disagree. Rank the draft above them with [5] Change priority, or "
                "cancel the draft."
            ) in stdout.splitlines()
            assert _section(stdout, "NEXT ACTIONS") == [
                "[1] Change text match",
                "[2] Change account",
                "[3] Change direction",
                "[4] Change outcome",
                "[5] Change priority",
                "[6] Inspect direct and changed rows",
                "[7] Save",
                "[8] Cancel draft (or b)",
                _ACTION + "This draft cannot apply.",
                _ACTION + "Nothing was written.",
            ]
            assert _saved(profile_file) == before

    def test_a_zero_amount_group_answered_with_a_category_writes_nothing(
        self,
    ) -> None:
        # Five fees of nothing on the current account move no money, so they
        # are asked after the savings transfer, which is skipped; the fees'
        # draft is then cancelled.
        fees = tuple((f"0{day}.03.2026", "Kortgebyr", "0,00") for day in range(1, 6))
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), current=fees)
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _republish(profile_file)
            before = _saved(profile_file)

            status, stdout, stderr = sort(profile_file, "s\ngroceries\n8\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            assert (
                "CANNOT APPLY: This answer sorts none of them: they have a zero "
                "amount, which has no direction, so no category sorts them. "
                "Cancel the draft, then skip the group with s or change those "
                "rules in rules.toml."
            ) in stdout.splitlines()
            assert _saved(profile_file) == before

    def test_each_reason_a_group_stays_unknown_is_said_in_plain_words(
        self,
    ) -> None:
        # Two fees of nothing join the groceries; the conflict starts after them.
        fees = (("01.03.2026", "NETTO 7 KBH", "0,00"),) * 2
        dated = _CONFLICTING_RULES.replace(
            "\nwhen.", "\nwhen.date_from = 2026-03-02\nwhen."
        )
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), current=CURRENT_ROWS + fees)
            _write_input(profile_file, "taxonomy.toml", TAXONOMY + _SNACKS)
            _write_input(profile_file, "rules.toml", dated)
            _republish(profile_file)
            before = _saved(profile_file)

            _, stdout, _ = sort(profile_file, "groceries\n8\nq\n")

            lines = stdout.splitlines()
            lead = "CANNOT APPLY: This answer sorts none of them:"
            assert lead in lines, stdout
            start = lines.index(lead)
            assert lines[start + 1 : start + 4] == [
                (
                    "  2 of them have a zero amount, which has no direction, so no "
                    "category sorts them."
                ),
                (
                    "  4 of them: rules r-hand-a, r-hand-b and r-sort-netto-kbh "
                    "would match them at priority 0 and disagree."
                ),
                (
                    "Rank the draft above them with [5] Change priority, or "
                    "cancel the draft."
                ),
            ]
            assert _saved(profile_file) == before

    def test_a_conflict_above_the_answer_is_named_at_its_own_priority(self) -> None:
        # The same two rules, both at priority 5, above the answer's rule.
        higher = _CONFLICTING_RULES.replace('"\nwhen.', '"\npriority = 5\nwhen.')
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY + _SNACKS)
            _write_input(profile_file, "rules.toml", higher)
            _republish(profile_file)

            _, stdout, _ = sort(profile_file, "groceries\n8\nq\n")

            assert (
                "CANNOT APPLY: This answer sorts none of them: rules r-hand-a and "
                "r-hand-b match them at priority 5 and disagree. Rank the draft "
                "above them with [5] Change priority, or cancel the draft."
            ) in stdout.splitlines()

    def test_a_conflict_holding_part_of_a_group_says_how_many_it_holds(
        self,
    ) -> None:
        # The rules start on the 9th: they hold the last two of the groceries.
        dated = _CONFLICTING_RULES.replace(
            "\nwhen.", "\nwhen.date_from = 2026-03-09\nwhen."
        )
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY + _SNACKS)
            _write_input(profile_file, "rules.toml", dated)
            _republish(profile_file)

            _, stdout, _ = sort(profile_file, "q\n")

            assert stdout.splitlines()[:2] == [
                '"netto kbh": 4 transactions, -200.00 DKK in total',
                (
                    "Unknown because rules r-hand-a and r-hand-b match 2 of them at "
                    "the same priority and disagree."
                ),
            ]

    def test_a_group_a_rule_conflict_holds_says_so_before_it_is_answered(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY + _SNACKS)
            _write_input(profile_file, "rules.toml", _CONFLICTING_RULES)
            _republish(profile_file)

            _, stdout, _ = sort(profile_file, "q\n")

            assert stdout.splitlines()[:2] == [
                '"netto kbh": 4 transactions, -200.00 DKK in total',
                (
                    "Unknown because rules r-hand-a and r-hand-b match them at the "
                    "same priority and disagree."
                ),
            ]


class ChangingSortedTransactionsTests(unittest.TestCase):
    def test_a_change_to_a_sorted_transaction_is_shown_and_declining_writes_nothing(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _write_input(profile_file, "rules.toml", _ADJUSTMENT_RULE)
            _republish(profile_file)
            before = _saved(profile_file)

            status, stdout, stderr = sort(profile_file, "groceries\n7\nn\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            # The group holds 3 unknowns, but its rule also matches the fourth.
            answered = _section(stdout, "WHAT WOULD CHANGE")
            assert answered == [
                "Newly sorted 3, sorted differently 1, made unknown 0, unchanged 3",
                "Money affected: in 0.00 DKK, out -200.00 DKK",
                (
                    "Direct matches: the rule would match 4 transactions directly: "
                    "3 in this group and 1 elsewhere."
                ),
            ]
            assert _section(stdout, _SORTED_CHANGES) == [
                "  Count: 1 transaction in total."
            ]
            # Save asks once more, since a sorted transaction changes.
            assert _section(stdout, "NEXT ACTIONS")[-1] == (
                _ACTION + _CONFIRM + "Nothing was written."
            )
            assert _saved(profile_file) == before
            assert _types(profile_file)["NETTO 2 KBH"] == "adjustment"

    def test_a_change_to_a_sorted_transaction_is_a_card_without_ids(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _write_input(profile_file, "rules.toml", _ADJUSTMENT_RULE)
            _republish(profile_file)

            _, stdout, _ = sort(profile_file, "groceries\n8\nq\n")

            lines = stdout.splitlines()
            assert "  Change: 1 of 1" in lines, stdout
            card = lines.index("  Change: 1 of 1")
            assert lines[card : card + 8] == [
                "  Change: 1 of 1",
                "  Date: 2026-03-12",
                "  Account: joint-current",
                "  Amount: -40.00 DKK",
                '  Description: "NETTO 2 KBH"',
                "  Now: Adjustment",
                "  After: Expense: Groceries",
                "",
            ]

    def test_a_sorted_transaction_claimed_as_transfer_reads_as_waiting(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _write_input(profile_file, "rules.toml", _ADJUSTMENT_RULE)
            _republish(profile_file)

            # No other account holds a leg the groceries could pair with.
            _, stdout, _ = sort(profile_file, "t\n8\nq\n")

            lines = stdout.splitlines()
            assert "  Change: 1 of 1" in lines, stdout
            card = lines.index("  Change: 1 of 1")
            assert lines[card + 5 : card + 7] == [
                "  Now: Adjustment",
                "  After: Transfer claim: waiting for the other leg",
            ]

    def test_a_sorted_other_leg_of_a_claim_says_why_it_changes(self) -> None:
        # "Til opsparing" is sorted by hand; claiming "fra lønkonto" pairs it.
        by_hand = (
            'format = 1\n\n[[rule]]\nid = "r-hand-savings"\n'
            'when.description_contains = "til opsparing"\n'
            'then.category = "groceries"\n'
        )
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _write_input(profile_file, "rules.toml", by_hand)
            _republish(profile_file)

            _, stdout, _ = sort(profile_file, "s\nt\n8\nq\n")

            lines = stdout.splitlines()
            assert "  Change: 1 of 1" in lines, stdout
            card = lines.index("  Change: 1 of 1")
            assert lines[card + 4 : card + 8] == [
                '  Description: "Til opsparing"',
                "  Now: Expense: Groceries",
                "  After: Transfer",
                (
                    "  Why: The new rule claims the other transaction as a transfer, "
                    "and this transaction is now paired as its counterpart."
                ),
            ]

    def test_past_two_changed_cards_the_rest_are_left_to_inspect(self) -> None:
        # Three of the four groceries are already sorted as adjustments.
        three = _ADJUSTMENT_RULE.replace(
            '"netto 2 kbh"', '["1234", "5678", "netto 2 kbh"]'
        )
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _write_input(profile_file, "rules.toml", three)
            _republish(profile_file)

            # One grocery is left; skip the two single groups before it.
            _, stdout, _ = sort(profile_file, "s\ns\ngroceries\n8\nq\n")

            lines = stdout.splitlines()
            assert _section(stdout, _SORTED_CHANGES) == [
                "  Count: 3 transactions in total."
            ]
            assert [line for line in lines if line.startswith("  Change: ")] == [
                "  Change: 1 of 3",
                "  Change: 2 of 3",
            ]
            assert (
                "1 more can be inspected with [6] Inspect direct and changed rows."
            ) in lines

    def test_inspect_pages_every_match_and_change_with_its_rules(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _write_input(profile_file, "rules.toml", _ADJUSTMENT_RULE)
            _republish(profile_file)

            # Inspect, page on past the last page, type a stray key, go back.
            _, stdout, _ = sort(profile_file, "groceries\n6\nn\nn\nx\nb\n8\nq\n")

            lines = stdout.splitlines()
            headings = [line for line in lines if line.startswith(_INSPECTED)]
            assert headings == [f"{_INSPECTED} · page {n}/2" for n in (1, 2, 2)]
            # Three cards a page: the fourth match, already sorted, is on page 2.
            assert f"{_INSPECTED} · page 2/2" in lines, stdout
            last = lines.index(f"{_INSPECTED} · page 2/2")
            assert lines[last + 1 : last + 11] == [
                _transaction_id(profile_file, "NETTO 2 KBH"),
                '  Description: "NETTO 2 KBH"',
                "  Booked / account: 2026-03-12; joint-current",
                "  Amount / direction: -40.00 DKK; outgoing",
                "  Match: Directly matched by the new rule.",
                "  Location: outside selected group",
                "  Change: sorted differently",
                "  Now · full provenance: adjustment by r-hand-netto-2",
                "  After · full provenance: expense Groceries by r-sort-netto-kbh",
                "Navigation: n next; p previous; b back",
            ]
            assert "Impact: Enter n, p or b." in lines

    def test_inspect_explains_the_other_leg_of_a_claimed_transfer(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))

            # Claiming "fra lønkonto" pairs it with "til opsparing", its other leg.
            _, stdout, _ = sort(profile_file, "s\nt\n6\nb\n8\nq\n")

            lines = stdout.splitlines()
            leg = _transaction_id(profile_file, "Til opsparing")
            assert leg in lines, stdout
            other = lines.index(leg)
            assert lines[other + 4 : other + 8] == [
                "  Match: Not matched directly; changed by an indirect effect.",
                "  Location: outside selected group",
                "  Why: This is the other side of the transfer claimed by the rule.",
                "  Change: newly sorted",
            ]

    def test_inspecting_a_draft_that_matches_nothing_says_so(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            # Contains "zzz", which no description holds; inspect, then cancel.
            _, stdout, _ = sort(profile_file, "groceries\n1\n2\nzzz\n6\n8\nq\n")

            assert _ACTION + "No matching transactions." in stdout.splitlines()
            assert _INSPECTED not in stdout

    def test_a_draft_changing_no_sorted_transaction_says_none(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            _, stdout, _ = sort(profile_file, "groceries\n8\nq\n")

            assert _section(stdout, _SORTED_CHANGES) == ["None."]

    def test_a_sorted_row_that_only_gains_an_agreeing_rule_is_not_asked_about(
        self,
    ) -> None:
        # A hand-written rule already sorts one grocery as the answer will.
        agreeing = (
            'format = 1\n\n[[rule]]\nid = "r-hand-netto-2"\n'
            'when.description_contains = "netto 2 kbh"\nthen.category = "groceries"\n'
        )
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _write_input(profile_file, "rules.toml", agreeing)
            _republish(profile_file)

            status, stdout, stderr = sort(profile_file, "groceries\n7\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            assert _CONFIRM not in stdout
            assert _types(profile_file)["NETTO 1234 KBH"] == "expense"

    def test_confirming_the_change_publishes_it(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _write_input(profile_file, "rules.toml", _ADJUSTMENT_RULE)
            _republish(profile_file)

            status, _, stderr = sort(profile_file, "groceries\n7\ny\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            assert _types(profile_file)["NETTO 2 KBH"] == "expense"

    def test_b_at_the_confirmation_goes_back_to_the_draft_kept(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _write_input(profile_file, "rules.toml", _ADJUSTMENT_RULE)
            _republish(profile_file)

            # Back from the confirmation, then Save and confirm the same draft.
            status, stdout, stderr = sort(profile_file, "groceries\n7\nb\n7\ny\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            assert len(_sections(stdout, "NEXT ACTIONS")) == 2, stdout
            assert _types(profile_file)["NETTO 2 KBH"] == "expense"

    def test_an_impact_changed_since_it_was_confirmed_shows_the_draft_again(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _write_input(profile_file, "rules.toml", _ADJUSTMENT_RULE)
            _republish(profile_file)
            publication = _saved(profile_file)[2]
            # While `y` is typed, the adjustment is widened to every grocery
            # and published, as an edit and `budget rebuild` would.
            widened = _ADJUSTMENT_RULE.replace('"netto 2 kbh"', '"netto"')
            typed: list[None] = []

            def widen_the_rule() -> None:
                typed.append(None)
                if len(typed) == 2:
                    _write_input(profile_file, "rules.toml", widened)
                    _republish(profile_file)

            status, stdout, stderr = sort(
                profile_file, "groceries\n7\ny\n8\nq\n", each_line=widen_the_rule
            )

            assert (status, stderr) == (EXIT_OK, "")
            answered = _section(stdout, "NEXT ACTIONS")
            assert answered[-1] == (
                _ACTION
                + _CONFIRM
                + "What this draft changes has changed since it was shown: "
                "nothing was written. Here is the draft again."
            )
            # The same draft, measured again: all 4 groceries are now sorted.
            lines = stdout.splitlines()
            changes = [i for i, line in enumerate(lines) if line == "WHAT WOULD CHANGE"]
            assert len(changes) == 2, stdout
            assert lines[changes[1] + 1] == (
                "Newly sorted 0, sorted differently 4, made unknown 0, unchanged 3"
            )
            rules = load_profile_file(profile_file).input_file("rules.toml")
            assert rules.read_text(encoding="utf-8") == widened
            # Only the widened rule's own rebuild published.
            assert _saved(profile_file)[2] == publication + 1

    def test_l_pages_every_change_with_its_rules_then_asks_again(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory))
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)
            _write_input(profile_file, "rules.toml", _ADJUSTMENT_RULE)
            _republish(profile_file)

            _, stdout, _ = sort(profile_file, "groceries\n7\nl\nn\nb\nn\nq\n")

            # The same pages as [6], three cards a page, then the question again.
            lines = stdout.splitlines()
            headings = [line for line in lines if line.startswith(_INSPECTED)]
            assert headings == [f"{_INSPECTED} · page {n}/2" for n in (1, 2)]
            last = lines.index(f"{_INSPECTED} · page 2/2")
            assert lines[last + 8 : last + 12] == [
                "  Now · full provenance: adjustment by r-hand-netto-2",
                "  After · full provenance: expense Groceries by r-sort-netto-kbh",
                "Navigation: n next; p previous; b back",
                "Impact: " + _CONFIRM + "Nothing was written.",
            ]


# Two references that hold only numbers: each normalises to nothing.
_REFERENCES: tuple[Row, ...] = (
    ("02.03.2026", "123456", "-20,00"),
    ("03.03.2026", "789012", "-10,00"),
)
_COVERS_EXACTLY = (
    "Your answer applies to this one, and to future ones with exactly this text."
)


class NumbersOnlyDescriptionTests(unittest.TestCase):
    def test_each_numbers_only_description_is_its_own_group_by_its_exact_text(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), current=_REFERENCES, savings=())

            status, stdout, stderr = sort(profile_file, "s\ns\ns\n")

            assert (status, stderr) == (EXIT_OK, "")
            blocks = [block.splitlines() for block in stdout.split("\n\n")]
            assert [block[:2] for block in blocks[:2]] == [
                ['"123456": 1 transaction, -20.00 DKK in total', _COVERS_EXACTLY],
                [
                    _ASKED + '"789012": 1 transaction, -10.00 DKK in total',
                    _COVERS_EXACTLY,
                ],
            ]

    def test_answering_one_reference_leaves_another_reference_unknown(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), current=_REFERENCES, savings=())
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            status, _, stderr = sort(profile_file, "groceries\n7\nq\n")

            assert (status, stderr) == (EXIT_OK, "")
            types = _types(profile_file)
            assert (types["123456"], types["789012"]) == ("expense", "unknown")

    def test_a_repeated_reference_is_one_group_sorted_by_one_answer(self) -> None:
        repeated = (*_REFERENCES, ("04.03.2026", "123456", "-30,00"))
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), current=repeated, savings=())
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            _, stdout, _ = sort(profile_file, "groceries\n7\nq\n")

            assert stdout.startswith('"123456": 2 transactions, -50.00 DKK in total')
            profile = load_profile_file(profile_file)
            with GoldStore(profile, read_only=True) as store:
                current = store.current()
                assert current is not None
                transactions = store.open(current.publication_id).transactions(
                    start_date=date.min, end_date=date.max, account_ids=None
                )
            assert sorted(
                (t.description, t.transaction_type)
                for t in transactions
                if t.account_id == "joint-current"
            ) == [("123456", "expense"), ("123456", "expense"), ("789012", "unknown")]

    def test_a_date_only_description_is_sorted_by_its_exact_text_alone(self) -> None:
        dates = (
            ("02.03.2026", "01-03-2026", "-20,00"),
            ("03.03.2026", "02-03-2026", "-10,00"),
        )
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), current=dates, savings=())
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            _, stdout, _ = sort(profile_file, "groceries\n7\nq\n")

            assert stdout.startswith('"01-03-2026": 1 transaction, -20.00 DKK')
            types = _types(profile_file)
            assert (types["01-03-2026"], types["02-03-2026"]) == ("expense", "unknown")

    def test_amounts_that_normalise_to_a_comma_are_sorted_by_exact_text(
        self,
    ) -> None:
        # Both normalise to ",", a text with no letters to tell them apart.
        amounts = (
            ("02.03.2026", "250,00", "-10,00"),
            ("03.03.2026", "1.234,56", "-20,00"),
        )
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), current=amounts, savings=())
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            _, stdout, _ = sort(profile_file, "groceries\n7\nq\n")

            assert stdout.startswith('"1.234,56": 1 transaction, -20.00 DKK')
            types = _types(profile_file)
            assert (types["1.234,56"], types["250,00"]) == ("expense", "unknown")

    def test_the_criteria_say_future_matches_need_exactly_this_text(self) -> None:
        with TemporaryDirectory() as directory:
            profile_file = _sortable(Path(directory), current=_REFERENCES, savings=())
            _write_input(profile_file, "taxonomy.toml", TAXONOMY)

            _, stdout, _ = sort(profile_file, "groceries\n7\nq\n")

            criteria = _section(stdout, "FUTURE MATCHING CRITERIA")
            assert criteria[0] == '  Text: [default] exact "123456"'
            # The impact does not say it again.
            assert "Future transactions" not in stdout
