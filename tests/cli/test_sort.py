# Copyright 2026 Therkel
"""Scripted sorting through the public command and current publication."""

import io
import sqlite3
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from typing import override
from unittest.mock import patch

from budget.cli import main
from budget.gold.store import GoldStore
from tests.cli.commands import check, decide, import_, rebuild
from tests.cli.imports import clean_checkout, write_ranges
from tests.cli.pipelines import Household, Prepared, household, prepared
from tests.importing.households import chained_payload, drop, incoming_payload, payload


def published(folder: Path) -> Household:
    home = household(folder)
    assert rebuild(home.profile_file)[0] == 0
    return home


def session(home: Household | Prepared, keys: str) -> str:
    output = io.StringIO()
    with (
        redirect_stdout(output),
        redirect_stderr(output),
        patch("sys.stdin", io.StringIO(keys)),
    ):
        status = main(["--profile", str(home.profile_file), "sort"], environ={})
    assert status == 0, output.getvalue()
    return output.getvalue()


def test_quit_preserves_the_displayed_publication(tmp_path: Path) -> None:
    home = published(tmp_path)
    rules = home.profile.input_file("rules.toml")
    before = rules.read_bytes()
    with GoldStore(home.profile) as store:
        current = store.current()
        output = session(home, "q\n")
        assert "Café" in output
        assert "-45.00 DKK" in output
        assert store.current() == current
    assert rules.read_bytes() == before


def street(tmp_path: Path) -> Prepared:
    home = prepared(tmp_path)
    data = chained_payload("01.03.2026", "02.03.2026", "03.03.2026").decode("cp1252")
    for text in ("Straße 42", "STRASSE 01/03/2026", "strasse 9"):
        data = data.replace("Café", text, 1)
    drop(home.profile, "joint-current", "danske-20260305.csv", data.encode("cp1252"))
    result = import_(
        home.profile_file,
        "--ranges",
        str(write_ranges(tmp_path, default=("2026-03-01", "2026-03-04"))),
    )
    assert result[0] == 0, result
    return home


def test_group_sums_casefolded_text_across_dates_and_digits(tmp_path: Path) -> None:
    home = street(tmp_path)
    output = session(home, "q\n")
    assert "3 transactions" in output
    assert "-135.00 DKK" in output
    assert all(
        text in output for text in ("Straße 42", "STRASSE 01/03/2026", "strasse 9")
    )


def test_search_uses_list_numbers_and_enter_suggests_only_a_draft(
    tmp_path: Path,
) -> None:
    home = household(tmp_path)
    taxonomy = home.profile.input_file("taxonomy.toml")
    with taxonomy.open("a", encoding="utf-8") as file:
        file.write('\n[category.market]\nname="Dagligvarer"\ngroup="food"\n')
    assert rebuild(home.profile_file)[0] == 0
    before = home.profile.input_file("rules.toml").read_bytes()
    output = session(home, "?\nDAGLIG\n999\n002\nb\n\nb\nq\n")
    assert "Suggested" in output
    assert "001 groceries" in output
    assert output.count("002 market  Dagligvarer  [food]") >= 2
    assert "Invalid number" in output
    assert output.count("Draft") == 2
    assert home.profile.input_file("rules.toml").read_bytes() == before


def test_save_covers_the_whole_unicode_group_and_passes_check(tmp_path: Path) -> None:
    home = street(tmp_path)
    output = session(home, "groceries\n7\nq\n")
    assert "Future" in output
    assert "Newly sorted 3" in output
    assert "0 unknown" in output
    assert check(home.profile_file)[0] == 0
    with GoldStore(home.profile) as store:
        assert [m.to_publication_id for m in store.pointer_history()] == [1, 2]
        assert [
            a.category_id
            for a in store.open(2).category_allocations(
                start_date=date.min, end_date=date.max
            )
        ] == ["groceries"] * 3


def test_stale_rules_require_a_rebuild_before_sorting(tmp_path: Path) -> None:
    home = published(tmp_path)
    rules = home.profile.input_file("rules.toml")
    with rules.open("a", encoding="utf-8") as file:
        file.write(
            '[[rule]]\nid="new"\nwhen.description_contains="other"\nthen.category="groceries"\n'
        )
    before = rules.read_bytes()
    output = io.StringIO()
    with (
        redirect_stderr(output),
        redirect_stdout(output),
        patch("sys.stdin", io.StringIO("1\n7\n")),
    ):
        status = main(["--profile", str(home.profile_file), "sort"], environ={})
    assert status != 0
    assert "budget rebuild" in output.getvalue()
    assert rules.read_bytes() == before


def test_save_refreshes_if_another_writer_published_at_prompt(tmp_path: Path) -> None:
    home = published(tmp_path)
    rules = home.profile.input_file("rules.toml")
    other = (
        '[[rule]]\nid="other"\nwhen.description_contains="Café"\n'
        'then.category="groceries"\n'
    )

    class Concurrent(io.StringIO):
        @override
        def readline(self, size: int = -1) -> str:
            line = super().readline(size)
            if line == "7\n":
                with rules.open("a", encoding="utf-8") as file:
                    file.write(other)
                assert rebuild(home.profile_file)[0] == 0
            return line

    output = io.StringIO()
    with redirect_stdout(output), patch("sys.stdin", Concurrent("1\n7\nq\n")):
        assert main(["--profile", str(home.profile_file), "sort"], environ={}) == 0
    assert "changed" in output.getvalue()
    assert "Newly sorted 0" in output.getvalue()
    assert "sort-" not in rules.read_text(encoding="utf-8")


def test_blank_taxonomy_creates_a_group_only_on_save(tmp_path: Path) -> None:
    home = household(tmp_path)
    taxonomy = home.profile.input_file("taxonomy.toml")
    taxonomy.write_bytes(b"format = 1\n")
    assert rebuild(home.profile_file)[0] == 0
    answers = "N\nCoffee shops\nEating out\nexpense\n"
    session(home, answers + "b\nq\n")
    assert taxonomy.read_bytes() == b"format = 1\n"
    output = session(home, answers + "7\nq\n")
    assert "0 unknown" in output
    assert check(home.profile_file)[0] == 0
    assert "[category.coffee-shops]" in taxonomy.read_text()
    assert "[group.eating-out]" in taxonomy.read_text()


def test_undo_restores_both_files_and_reopens_group(tmp_path: Path) -> None:
    home = published(tmp_path)
    paths = [home.profile.input_file(name) for name in ("rules.toml", "taxonomy.toml")]
    original = [p.read_bytes() for p in paths]
    output = session(home, "n\nCoffee\nFun\nexpense\n7\nU\nu\nq\n")
    assert output.count("Café") >= 2
    assert "Nothing to undo" in output
    assert [p.read_bytes() for p in paths] == original
    assert check(home.profile_file)[0] == 0
    with GoldStore(home.profile) as store:
        assert len(store.pointer_history()) == 3


def test_publication_failure_rolls_back_both_inputs(tmp_path: Path) -> None:
    home = published(tmp_path)
    paths = [home.profile.input_file(name) for name in ("rules.toml", "taxonomy.toml")]
    original = [p.read_bytes() for p in paths]
    connect = sqlite3.connect

    def read_only(database: str, *, uri: bool) -> sqlite3.Connection:
        connection = connect(database, uri=uri)
        if "gold" in database:
            connection.execute("PRAGMA query_only=ON")
        return connection

    output = io.StringIO()
    with (
        patch("sqlite3.connect", read_only),
        redirect_stderr(output),
        redirect_stdout(output),
        patch("sys.stdin", io.StringIO("n\nCoffee\nFun\nexpense\n7\n")),
    ):
        status = main(["--profile", str(home.profile_file), "sort"], environ={})
    assert status != 0
    assert "restored" in output.getvalue()
    assert [p.read_bytes() for p in paths] == original
    with GoldStore(home.profile) as store:
        assert len(store.pointer_history()) == 1


def test_production_answers_are_backed_up(tmp_path: Path) -> None:
    with patch("subprocess.run", side_effect=clean_checkout):
        home = household(tmp_path, name="production")
        assert rebuild(home.profile_file)[0] == 0
        backups = home.profile.backup_path(".")
        before = set(backups.iterdir())
        session(home, "1\n7\nq\n")
        assert len(set(backups.iterdir()) - before) == 1


def test_failed_backup_reports_the_published_answer(tmp_path: Path) -> None:
    with patch("subprocess.run", side_effect=clean_checkout):
        home = household(tmp_path, name="production")
        assert rebuild(home.profile_file)[0] == 0
        output = io.StringIO()
        with (
            patch.object(Path, "rename", side_effect=OSError("disk full")),
            redirect_stderr(output),
            redirect_stdout(output),
            patch("sys.stdin", io.StringIO("1\n7\n")),
        ):
            status = main(["--profile", str(home.profile_file), "sort"], environ={})
        assert status != 0
        assert "Answer published" in output.getvalue()
        assert "budget backup" in output.getvalue()
        with GoldStore(home.profile) as store:
            assert len(store.pointer_history()) == 2


def test_editing_text_narrows_and_reasks_the_remainder(tmp_path: Path) -> None:
    home = street(tmp_path)
    output = session(
        home, "1\n1\nregex\n[\n1\nexact\nStraße 42\n2\njoint-current\n3\nout\n7\nq\n"
    )
    assert "Invalid regex" in output
    assert "exact" in output
    assert "joint-current (chosen)" in output
    assert "negative (chosen)" in output
    assert "Newly sorted 1" in output
    assert "2 unknown" in output
    assert "strasse 9" in output.split("2 unknown")[-1]


def test_overlap_shows_conflict_and_requires_consent_to_reclassify(
    tmp_path: Path,
) -> None:
    home = street(tmp_path)
    with home.profile.input_file("rules.toml").open("a", encoding="utf-8") as file:
        file.write(
            '[[rule]]\nid="old"\nwhen.description_contains="42"\nthen.adjustment="test"\n'
        )
    assert rebuild(home.profile_file)[0] == 0
    before = home.profile.input_file("rules.toml").read_bytes()
    keys = "1\n7\n5\nabove\nold\n6\nb\n7\n"
    output = session(home, keys + "b\nb\nq\n")
    assert "conflict" in output
    assert "old" in output
    assert "priority 0" in output
    assert "Reclassified 1" in output
    assert "Now adjustment" in output
    assert "After expense" in output
    assert "changed from 0" in output
    assert "Outside group 1" in output
    assert home.profile.input_file("rules.toml").read_bytes() == before
    assert "0 unknown" in session(home, keys + "Y\nq\n")


def test_transfer_waits_without_hiding_money_or_repeating_question(
    tmp_path: Path,
) -> None:
    home = published(tmp_path)
    output = session(home, "1\n4\nt\n7\nq\n")
    assert "Waiting for another transfer leg 1" in output
    assert "1 unknown" in output
    assert "out -45.00 DKK" in output
    again = session(home, "q\n")
    assert "1 waiting" in again
    assert "Category ID" not in again
    assert "transfer_claim" in home.profile.input_file("rules.toml").read_text()


def test_pair_batch_publishes_once_and_undo_restores_both_legs(tmp_path: Path) -> None:
    home = prepared(tmp_path)
    for account, data in (
        ("joint-current", payload("01.03.2026")),
        ("joint-savings", incoming_payload("01.03.2026")),
    ):
        drop(home.profile, account, "danske-20260305.csv", data)
    ranges = write_ranges(tmp_path, default=("2026-03-01", "2026-03-04"))
    assert import_(home.profile_file, "--ranges", str(ranges))[0] == 0
    output = session(home, "P\n1\n1\n\n7\nu\nq\n")
    assert "[x]" in output
    assert "[ ]" in output
    assert "Fra lønkonto" in output
    assert "Newly sorted 2" in output
    assert "0 unknown" in output
    assert "Undone" in output
    with GoldStore(home.profile) as store:
        assert len(store.pointer_history()) == 3
        assert [
            r.transaction_type
            for r in store.open(2).transactions(start_date=date.min, end_date=date.max)
        ] == ["transfer"] * 2


def test_monthly_totals_and_back_after_skipping(tmp_path: Path) -> None:
    home = published(tmp_path)
    output = session(home, "M\nI\nb\nS\nB\n1\n7\nm\nq\n")
    assert "2026-03" in output
    assert "Unknown out -45.00 DKK" in output
    assert "Outgoing out -45.00 DKK" in output
    assert "Transfers" in output
    assert "Income" in output
    assert "1 sorted" in output
    assert "100%" in output
    assert "Skipped" in output
    assert "0 sorted" in output


def test_interrupt_keeps_saved_answers_and_exits_130(tmp_path: Path) -> None:
    home = published(tmp_path)

    class Interrupted(io.StringIO):
        @override
        def readline(self, size: int = -1) -> str:
            line = super().readline(size)
            if not line:
                raise KeyboardInterrupt
            return line

    errors = io.StringIO()
    with patch("sys.stdin", Interrupted("1\n7\n")), redirect_stderr(errors):
        try:
            status = main(["--profile", str(home.profile_file), "sort"], environ={})
        except KeyboardInterrupt:
            status = None
    assert status == 130
    assert len(errors.getvalue().splitlines()) == 1
    assert "saved answers remain" in errors.getvalue()
    assert "0 unknown" in session(home, "q\n")


def test_no_color_overrides_forced_terminal_styles(tmp_path: Path) -> None:
    home = published(tmp_path)

    def output(environment: dict[str, str]) -> str:
        out = io.StringIO()
        with redirect_stdout(out), patch("sys.stdin", io.StringIO("1\nq\n")):
            assert (
                main(["--profile", str(home.profile_file), "sort"], environ=environment)
                == 0
            )
        return out.getvalue()

    forced = output({"FORCE_COLOR": "1"})
    assert all(f"\x1b[{code}m" in forced for code in (1, 31, 33))
    assert "\x1b" not in output({"FORCE_COLOR": "1", "NO_COLOR": "1"})
    assert "\x1b" not in output({"TERM": "dumb"})


def test_conflict_count_and_evidence_are_visible_before_answer(tmp_path: Path) -> None:
    home = street(tmp_path)
    with home.profile.input_file("rules.toml").open("a", encoding="utf-8") as file:
        for key, outcome in [
            ("first", 'category="groceries"'),
            ("second", 'adjustment="other"'),
        ]:
            file.write(
                f'[[rule]]\nid="{key}"\npriority=5\nwhen.description_contains="strasse"\nthen.{outcome}\n'
            )
    assert rebuild(home.profile_file)[0] == 0
    output = session(home, "1\n7\nb\nq\n")
    assert "conflict holds 3" in output.split("Category ID")[0]
    assert "first" in output
    assert "second" in output
    assert "higher priority" in output
    with GoldStore(home.profile) as store:
        assert len(store.pointer_history()) == 2


def test_zero_has_no_direction_and_cannot_create_a_dead_claim(tmp_path: Path) -> None:
    home = prepared(tmp_path)
    drop(
        home.profile,
        "joint-current",
        "danske-20260305.csv",
        payload("01.03.2026").replace(b"-45,00", b"0,00"),
    )
    ranges = write_ranges(tmp_path, default=("2026-03-01", "2026-03-04"))
    assert import_(home.profile_file, "--ranges", str(ranges))[0] == 0
    output = session(home, "1\n7\nb\nt\n7\nq\n")
    assert "Zero amounts have no direction" in output
    with GoldStore(home.profile) as store:
        assert len(store.pointer_history()) == 1


def test_unusable_backup_destination_refuses_before_prompt(tmp_path: Path) -> None:
    with patch("subprocess.run", side_effect=clean_checkout):
        home = household(tmp_path, name="production")
        assert rebuild(home.profile_file)[0] == 0
        backups = home.profile.backup_path(".")
        backups.rename(tmp_path / "previous")
        backups.write_bytes(b"occupied")
        output = io.StringIO()
        with (
            redirect_stdout(output),
            redirect_stderr(output),
            patch("sys.stdin", io.StringIO("q\n")),
        ):
            status = main(["--profile", str(home.profile_file), "sort"], environ={})
        assert status != 0
        assert "backup" in output.getvalue()
        assert "Café" not in output.getvalue()


def test_shared_text_counts_deselected_pair_as_outside(tmp_path: Path) -> None:
    home = prepared(tmp_path)
    data = chained_payload("01.03.2026", "02.03.2026")
    drop(home.profile, "joint-current", "danske-20260305.csv", data)
    incoming = (
        data.replace(b"-45,", b"45,")
        .replace(b"955,", b"1045,")
        .replace(b"910,", b"1090,")
        .decode("cp1252")
        .replace("Café", "Deposit")
    )
    drop(
        home.profile, "joint-savings", "danske-20260305.csv", incoming.encode("cp1252")
    )
    ranges = write_ranges(tmp_path, default=("2026-03-01", "2026-03-04"))
    assert import_(home.profile_file, "--ranges", str(ranges))[0] == 0
    output = session(home, "p\n2\n\nb\nq\n")
    assert "Outside group 2" in output
    assert "Newly sorted 4" in output
    with GoldStore(home.profile) as store:
        assert len(store.pointer_history()) == 1


def test_monthly_refund_reverses_outgoing_not_income(tmp_path: Path) -> None:
    home = prepared(tmp_path)
    drop(
        home.profile,
        "joint-current",
        "danske-20260305.csv",
        incoming_payload("01.03.2026"),
    )
    ranges = write_ranges(tmp_path, default=("2026-03-01", "2026-03-04"))
    assert import_(home.profile_file, "--ranges", str(ranges))[0] == 0
    output = session(home, "1\n7\nm\nq\n")
    assert "Outgoing in 45.00 DKK" in output
    assert "Income 0" in output


def test_interrupted_production_backup_names_recovery(tmp_path: Path) -> None:
    with patch("subprocess.run", side_effect=clean_checkout):
        home = household(tmp_path, name="production")
        assert rebuild(home.profile_file)[0] == 0
        errors = io.StringIO()
        with (
            patch.object(Path, "rename", side_effect=KeyboardInterrupt),
            redirect_stderr(errors),
            patch("sys.stdin", io.StringIO("1\n7\n")),
        ):
            status = main(["--profile", str(home.profile_file), "sort"], environ={})
        assert status == 130
        assert "published" in errors.getvalue()
        assert "budget backup" in errors.getvalue()


def test_undo_reopens_a_skipped_remainder_then_the_previous_answer(
    tmp_path: Path,
) -> None:
    home = street(tmp_path)
    output = session(
        home, "1\n1\ncontains\n42\n7\n1\n1\ncontains\nSTRASSE 01\n7\ns\nu\nu\nq\n"
    )
    assert output.count("Undone.") == 2
    assert "Straße 42" in output.split("Undone.")[-1]


def test_undo_refuses_external_edits_even_if_they_are_invalid(tmp_path: Path) -> None:
    home = published(tmp_path)
    rules = home.profile.input_file("rules.toml")

    class Edited(io.StringIO):
        @override
        def readline(self, size: int = -1) -> str:
            line = super().readline(size)
            if line == "u\n":
                rules.write_bytes(b"unfinished edit")
            return line

    output = io.StringIO()
    with redirect_stdout(output), patch("sys.stdin", Edited("1\n7\nu\nq\n")):
        status = main(["--profile", str(home.profile_file), "sort"], environ={})
    assert "Cannot undo" in output.getvalue()
    assert status == 0
    assert rules.read_bytes() == b"unfinished edit"


def test_reserved_type_can_be_a_category_name(tmp_path: Path) -> None:
    home = published(tmp_path)
    assert "0 unknown" in session(home, "n\nTransfer\nfood\n7\nq\n")
    assert (
        "[category.transfer-2]" in home.profile.input_file("taxonomy.toml").read_text()
    )


def test_empty_description_matches_only_empty_text(tmp_path: Path) -> None:
    home = prepared(tmp_path)
    drop(
        home.profile,
        "joint-current",
        "danske-20260305.csv",
        payload("01.03.2026").replace("Café".encode("cp1252"), b""),
    )
    ranges = write_ranges(tmp_path, default=("2026-03-01", "2026-03-04"))
    assert import_(home.profile_file, "--ranges", str(ranges))[0] == 0
    assert "Newly sorted 1" in session(home, "1\n7\nq\n")
    assert "description_regex" in home.profile.input_file("rules.toml").read_text()


def test_ambiguous_pairs_explain_why_claims_cannot_settle(tmp_path: Path) -> None:
    home = prepared(tmp_path)
    data = chained_payload("01.03.2026", "01.03.2026").replace(
        "Café".encode("cp1252"), b"Other", 1
    )
    drop(home.profile, "joint-current", "danske-20260305.csv", data)
    drop(
        home.profile,
        "joint-savings",
        "danske-20260305.csv",
        incoming_payload("01.03.2026"),
    )
    ranges = write_ranges(tmp_path, default=("2026-03-01", "2026-03-04"))
    assert import_(home.profile_file, "--ranges", str(ranges))[0] == 0
    output = session(home, "p\n\n7\nb\nq\n")
    assert "competing transfer" in output
    assert "holds 3" in output
    with GoldStore(home.profile) as store:
        assert len(store.pointer_history()) == 1


def test_inspection_explains_manual_decision_winning(tmp_path: Path) -> None:
    home = street(tmp_path)
    with GoldStore(home.profile) as store:
        first = store.open(1).transactions(start_date=date.min, end_date=date.max)[0]
    assert (
        decide(
            home.profile_file,
            "classify",
            first.transaction_id[:8],
            "--adjustment",
            "--reason",
            "Synthetic correction",
        )[0]
        == 0
    )
    output = session(home, "1\n6\nb\n7\nq\n")
    assert "manual decision" in output
    assert "Unchanged 1" in output
    assert "Newly sorted 2" in output
    assert "0 unknown" in output


def test_dead_match_explains_that_no_group_member_matches(tmp_path: Path) -> None:
    home = published(tmp_path)
    output = session(home, "1\n1\nstarts-with\nUnrelated\n7\nb\nq\n")
    assert "No matching transaction in this group" in output
    with GoldStore(home.profile) as store:
        assert len(store.pointer_history()) == 1


def test_progress_tracks_money_out_separately_from_count(tmp_path: Path) -> None:
    home = street(tmp_path)
    output = session(home, "1\n1\ncontains\n42\n7\nq\n")
    assert "Money out 33% DKK" in output
    assert "Remaining out -90.00 DKK" in output


def test_numeric_id_beats_position_and_shows_the_chosen_category(
    tmp_path: Path,
) -> None:
    home = household(tmp_path)
    taxonomy = home.profile.input_file("taxonomy.toml")
    with taxonomy.open("a", encoding="utf-8") as file:
        file.write('[category.1]\nname="Bakery"\ngroup="food"\n')
    assert rebuild(home.profile_file)[0] == 0
    output = session(home, "1\n7\nq\n")
    assert "Bakery [food]" in output
    with GoldStore(home.profile) as store:
        allocations = store.open(2).category_allocations(
            start_date=date.min, end_date=date.max
        )
        assert [a.category_id for a in allocations] == ["1"]


def test_one_claim_previews_and_publishes_the_indirect_counterpart(
    tmp_path: Path,
) -> None:
    home = prepared(tmp_path)
    for account, data in (
        ("joint-current", payload("01.03.2026")),
        ("joint-savings", incoming_payload("01.03.2026")),
    ):
        drop(home.profile, account, "danske-20260305.csv", data)
    ranges = write_ranges(tmp_path, default=("2026-03-01", "2026-03-04"))
    assert import_(home.profile_file, "--ranges", str(ranges))[0] == 0
    output = session(home, "t\n6\nb\n7\nq\n")
    assert "Indirect change" in output
    assert "After transfer" in output
    assert "0 unknown" in output
    assert check(home.profile_file)[0] == 0


def test_inspection_marks_already_classified_text_outside_unknown_group(
    tmp_path: Path,
) -> None:
    home = street(tmp_path)
    with home.profile.input_file("rules.toml").open("a", encoding="utf-8") as file:
        file.write(
            '[[rule]]\nid="first"\nwhen.description_contains="42"\n'
            'then.category="groceries"\n'
        )
    assert rebuild(home.profile_file)[0] == 0
    output = session(home, "1\n6\nb\nb\nq\n")
    assert "Outside group  2026-03-01" in output
    assert "rules first" in output
