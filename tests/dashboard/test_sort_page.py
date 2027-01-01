# Copyright 2026 Therkel
"""The dashboard's sort page: tick the suggested categories, save them at once.

ADR-022 lets this page write: each ticked group becomes the rule `budget
sort` would write, and all of them are published together. The households
are synthetic, imported and published through the real pipeline.
"""

import unittest
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from fastapi.testclient import TestClient

from budget.backups import BackupWriteError
from budget.dashboard import create_app, set_passphrase
from budget.locking import writer_lock
from budget.profiles import Profile, load_profile_file
from budget.sort_answers import Draft, Impact, measure
from tests.cli.commands import rebuild
from tests.cli.imports import clean_checkout
from tests.cli.test_sort_command import (
    Row,
    current_publication,
    export,
    published_household,
    rules_in,
)
from tests.dashboard.pages import read

PHRASE = "the household phrase"
AARHUS_IS_GROCERIES = (
    '[[rule]]\nid = "r-aarhus"\n'
    'when.description_contains = "Aarhus"\nthen.category = "groceries"\n'
)


@dataclass(frozen=True)
class Phone:
    """A logged-in phone, and the profile its dashboard serves."""

    client: TestClient
    profile: Profile
    profile_file: Path


def phone(
    folder: Path,
    *rows: Row,
    rules: str = AARHUS_IS_GROCERIES,
    name: str = "development",
) -> Phone:
    """Publish the rows, then log in to the household's dashboard."""
    profile_file = published_household(folder, export(*rows), rules=rules, name=name)
    with profile_file.open("a", encoding="utf-8") as file:
        secret = folder / "secrets" / "dashboard-passphrase"
        file.write(f"\n[dashboard]\npassphrase_file = '{secret}'\n")
    profile = load_profile_file(profile_file)
    set_passphrase(profile, PHRASE)
    # A phone sees a server error as a 500 page, not as an exception.
    client = TestClient(
        create_app(profile, clock=lambda: datetime.now(UTC)),
        follow_redirects=False,
        raise_server_exceptions=False,
    )
    assert client.post("/login", data={"passphrase": PHRASE}).status_code == 303
    return Phone(client, profile, profile_file)


# Two sorted Netto Aarhus rows point "Netto" to groceries; the café shares no
# word and no bank label with anything sorted.
SUGGESTED_AND_NOT: tuple[Row, ...] = (
    ("01.03.2026", "Netto Aarhus", -100),
    ("01.03.2026", "Netto Aarhus", -50),
    ("02.03.2026", "Netto Vesterbro", -80),
    ("03.03.2026", "Café", -45, "Fritid", "Café"),
)


class SortPageTests(unittest.TestCase):
    def test_each_suggested_group_is_listed_ticked_with_its_category(self) -> None:
        signed_in = phone(
            Path(self.enterContext(TemporaryDirectory())), *SUGGESTED_AND_NOT
        )

        response = signed_in.client.get("/sortering")

        assert response.status_code == 200
        page = read(response.text)
        assert page.checked("answer") == {"groceries:Netto Vesterbro"}
        assert page.text_of("sort-row-1") == (
            "Netto Vesterbro → Groceries 100 % enige · 1 postering · 80,00 kr. ud"
        )
        assert page.text_of("sort-unsuggested") == (
            "1 gruppe uden forslag. Sortér den med budget sort på pc'en."
        )
        assert page.text_of("sort-progress") == "54 % af pengene ud er sorteret."

    def test_saving_writes_a_rule_for_each_ticked_group_in_one_publish(
        self,
    ) -> None:
        # Føtex shares the bank labels of the sorted Netto Aarhus rows, so it
        # is suggested too, but left unticked.
        signed_in = phone(
            Path(self.enterContext(TemporaryDirectory())),
            *SUGGESTED_AND_NOT,
            ("04.03.2026", "Føtex", -70),
        )
        publication = current_publication(signed_in.profile)

        saved = signed_in.client.post(
            "/sortering",
            data={
                "publication": str(publication),
                "answer": ["groceries:Netto Vesterbro"],
            },
        )

        assert (saved.status_code, saved.headers.get("location")) == (
            303,
            "/sortering",
        )
        assert [rule["id"] for rule in rules_in(signed_in.profile)] == [
            "r-aarhus",
            "r-sort-netto-vesterbro",
        ]
        assert current_publication(signed_in.profile) == publication + 1
        page = read(signed_in.client.get("/sortering").text)
        assert page.text_of("sort-progress") == "66 % af pengene ud er sorteret."
        assert page.choices("answer") == {"groceries:Føtex"}

    def test_a_list_from_an_older_publication_writes_nothing(self) -> None:
        # Between opening the page and saving it, another command publishes.
        signed_in = phone(
            Path(self.enterContext(TemporaryDirectory())), *SUGGESTED_AND_NOT
        )
        shown = read(signed_in.client.get("/sortering").text).hidden("publication")
        rules = signed_in.profile.input_file("rules.toml")
        rules.write_text(
            rules.read_text(encoding="utf-8") + '\n[[rule]]\nid = "r-cafe"\n'
            'when.description_contains = "Café"\nthen.category = "household"\n',
            encoding="utf-8",
        )
        assert rebuild(signed_in.profile_file)[0] == 0
        rules_before = rules_in(signed_in.profile)

        saved = signed_in.client.post(
            "/sortering",
            data={"publication": shown, "answer": ["groceries:Netto Vesterbro"]},
        )

        assert saved.status_code == 409
        page = read(saved.text)
        assert page.text_of("sort-notice") == (
            "Listen er ændret, siden du åbnede den, så intet er gemt. "
            "Her er den nye liste."
        )
        assert page.hidden("publication") == str(current_publication(signed_in.profile))
        assert rules_in(signed_in.profile) == rules_before

    def test_a_save_while_another_command_writes_writes_nothing(self) -> None:
        signed_in = phone(
            Path(self.enterContext(TemporaryDirectory())), *SUGGESTED_AND_NOT
        )
        shown = read(signed_in.client.get("/sortering").text).hidden("publication")
        rules_before = rules_in(signed_in.profile)

        with writer_lock(signed_in.profile):
            saved = signed_in.client.post(
                "/sortering",
                data={"publication": shown, "answer": ["groceries:Netto Vesterbro"]},
            )

        assert saved.status_code == 409
        assert read(saved.text).text_of("sort-notice") == (
            "Budget gemmer noget andet lige nu, så intet er gemt. Prøv igen om lidt."
        )
        assert rules_in(signed_in.profile) == rules_before

    def test_ticked_answers_that_would_move_sorted_transactions_write_nothing(
        self,
    ) -> None:
        # "Netto" points to groceries, but its rule would also take the sorted
        # Netto Køge row from household. A phone can't ask about that.
        signed_in = phone(
            Path(self.enterContext(TemporaryDirectory())),
            ("01.03.2026", "Netto Aarhus", -100),
            ("01.03.2026", "Netto Aarhus", -50),
            ("02.03.2026", "Netto Aarhus", -60),
            ("02.03.2026", "Netto Køge", -30),
            ("03.03.2026", "Netto", -80),
            rules=AARHUS_IS_GROCERIES + '\n[[rule]]\nid = "r-koge"\n'
            'when.description_contains = "Køge"\nthen.category = "household"\n',
        )
        shown = read(signed_in.client.get("/sortering").text).hidden("publication")
        rules_before = rules_in(signed_in.profile)

        saved = signed_in.client.post(
            "/sortering", data={"publication": shown, "answer": ["groceries:Netto"]}
        )

        assert saved.status_code == 409
        assert read(saved.text).text_of("sort-notice") == (
            "Svarene ville også ændre 1 sorteret postering, så intet er gemt. "
            "Fjern fluebenet, eller sortér med budget sort på pc'en."
        )
        assert rules_in(signed_in.profile) == rules_before

    def test_a_save_without_a_login_writes_nothing(self) -> None:
        signed_in = phone(
            Path(self.enterContext(TemporaryDirectory())), *SUGGESTED_AND_NOT
        )
        shown = read(signed_in.client.get("/sortering").text).hidden("publication")
        rules_before = rules_in(signed_in.profile)
        stranger = TestClient(signed_in.client.app, follow_redirects=False)

        saved = stranger.post(
            "/sortering",
            data={"publication": shown, "answer": ["groceries:Netto Vesterbro"]},
        )

        assert (saved.status_code, saved.headers.get("location")) == (303, "/login")
        assert rules_in(signed_in.profile) == rules_before

    def test_the_overview_and_the_sort_page_link_to_each_other(self) -> None:
        signed_in = phone(
            Path(self.enterContext(TemporaryDirectory())), *SUGGESTED_AND_NOT
        )

        overview = read(signed_in.client.get("/", follow_redirects=True).text)
        sorting = read(signed_in.client.get("/sortering").text)

        assert overview.attributes("sort-link").get("href") == "/sortering"
        assert sorting.attributes("overview-link").get("href") == "/"

    def test_answers_whose_effect_changed_before_the_lock_write_nothing(
        self,
    ) -> None:
        # Another command edits rules.toml right after the page measured the
        # ticked answers, before the save takes the writer lock.
        signed_in = phone(
            Path(self.enterContext(TemporaryDirectory())), *SUGGESTED_AND_NOT
        )
        shown = read(signed_in.client.get("/sortering").text).hidden("publication")
        rules = signed_in.profile.input_file("rules.toml")
        edited = rules.read_text(encoding="utf-8") + (
            '\n[[rule]]\nid = "r-vesterbro"\n'
            'when.description_contains = "Vesterbro"\nthen.category = "household"\n'
        )

        def measured_then_edited(profile: Profile, drafts: Sequence[Draft]) -> Impact:
            impact = measure(profile, drafts)
            rules.write_text(edited, encoding="utf-8")
            return impact

        with mock.patch(
            "budget.dashboard.features.sorting.measure", measured_then_edited
        ):
            saved = signed_in.client.post(
                "/sortering",
                data={"publication": shown, "answer": ["groceries:Netto Vesterbro"]},
            )

        assert saved.status_code == 409
        assert read(saved.text).text_of("sort-notice") == (
            "Listen er ændret, siden du åbnede den, så intet er gemt. "
            "Her er den nye liste."
        )
        assert rules.read_text(encoding="utf-8") == edited


class ShownIsSavedTests(unittest.TestCase):
    def test_an_answer_whose_suggestion_changed_since_shown_writes_nothing(
        self,
    ) -> None:
        # The page showed Netto Vesterbro going to household; it is now
        # suggested as groceries, so the answer shown is not the one saved.
        signed_in = phone(
            Path(self.enterContext(TemporaryDirectory())), *SUGGESTED_AND_NOT
        )
        shown = str(current_publication(signed_in.profile))
        before = signed_in.profile.input_file("rules.toml").read_bytes()

        saved = signed_in.client.post(
            "/sortering",
            data={"publication": shown, "answer": ["household:Netto Vesterbro"]},
        )

        assert saved.status_code == 409
        assert read(saved.text).text_of("sort-notice") == (
            "Listen er ændret, siden du åbnede den, så intet er gemt. "
            "Her er den nye liste."
        )
        assert signed_in.profile.input_file("rules.toml").read_bytes() == before

    def test_saving_with_nothing_ticked_writes_nothing(self) -> None:
        signed_in = phone(
            Path(self.enterContext(TemporaryDirectory())), *SUGGESTED_AND_NOT
        )
        shown = current_publication(signed_in.profile)
        before = signed_in.profile.input_file("rules.toml").read_bytes()

        saved = signed_in.client.post("/sortering", data={"publication": str(shown)})

        assert saved.status_code == 303
        assert signed_in.profile.input_file("rules.toml").read_bytes() == before
        assert current_publication(signed_in.profile) == shown


class ProductionPhoneTests(unittest.TestCase):
    def test_a_save_no_backup_could_follow_is_refused_before_writing(self) -> None:
        signed_in = phone(
            Path(self.enterContext(TemporaryDirectory())),
            *SUGGESTED_AND_NOT,
            name="production",
        )
        # Gold's legacy extracts, which no backup set covers yet.
        (signed_in.profile.stores / "gold").mkdir()
        shown = current_publication(signed_in.profile)
        before = signed_in.profile.input_file("rules.toml").read_bytes()

        with mock.patch("subprocess.run", side_effect=clean_checkout):
            saved = signed_in.client.post(
                "/sortering",
                data={
                    "publication": str(shown),
                    "answer": ["groceries:Netto Vesterbro"],
                },
            )

        assert saved.status_code == 409
        assert read(saved.text).text_of("sort-notice") == (
            "Der kan ikke tages en backup lige nu, så intet er gemt. "
            "Kør budget backup på pc'en for at se hvorfor."
        )
        assert signed_in.profile.input_file("rules.toml").read_bytes() == before

    def test_a_backup_that_fails_after_a_save_says_the_answers_are_saved(
        self,
    ) -> None:
        signed_in = phone(
            Path(self.enterContext(TemporaryDirectory())),
            *SUGGESTED_AND_NOT,
            name="production",
        )
        shown = current_publication(signed_in.profile)
        failure = BackupWriteError("the disk is full")

        with (
            mock.patch("subprocess.run", side_effect=clean_checkout),
            mock.patch("budget.sort_answers.back_up", side_effect=failure),
        ):
            saved = signed_in.client.post(
                "/sortering",
                data={
                    "publication": str(shown),
                    "answer": ["groceries:Netto Vesterbro"],
                },
            )

        assert saved.status_code == 200
        assert read(saved.text).text_of("sort-notice") == (
            "Svarene er gemt, men der kunne ikke tages en backup bagefter. "
            "Kør budget backup på pc'en."
        )
        assert current_publication(signed_in.profile) == shown + 1
