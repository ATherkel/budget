# Copyright 2026 Therkel
"""Category and group detail: the entries behind an overview figure.

Expected values are the "Spending detail" worked examples in
`report-contract.md`, over the synthetic worked-example publication; the
dashboard is driven in-process.
"""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from budget.dashboard import create_app
from budget.gold import Classification, GoldRecords, GoldResult, ReportingMonth
from budget.gold.store import GoldStore
from tests.dashboard.households import HOUSEHOLD_PHRASE, dashboard_profile
from tests.dashboard.pages import Page, read
from tests.gold.publishing import CONFIGURATION, RECIPE
from tests.gold.worked_example import CURRENT, PUBLICATION, RECORDS, SAVINGS

# The worked examples' reference date: May is the current month.
REFERENCE_DATE = "2026-05-14"

PINNED = (
    f"publication=1&reference_date={REFERENCE_DATE}&account={CURRENT}&account={SAVINGS}"
)
MODE_STATE = "&mode=simple&tab=overview&comparison=amounts"


def logged_in(
    tmp_path: Path, publications: int = 1, records: GoldRecords = RECORDS
) -> TestClient:
    """Publish `records` `publications` times and log in to the dashboard."""
    profile = dashboard_profile(tmp_path)
    with GoldStore(profile) as store:
        for publication_id in range(1, publications + 1):
            published = replace(PUBLICATION, publication_id=publication_id)
            store.publish(GoldResult(published, records), RECIPE, CONFIGURATION)
    client = TestClient(
        create_app(profile, clock=lambda: datetime(2026, 5, 14, 10, tzinfo=UTC)),
        follow_redirects=False,
    )
    login = client.post("/login", data={"passphrase": HOUSEHOLD_PHRASE})
    assert login.status_code == 303, "the household passphrase did not log in"
    return client


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return logged_in(tmp_path)


def report(client: TestClient, month: str) -> Page:
    """Return the overview's report fragment for both accounts in `month`."""
    response = client.get(
        "/report",
        params={
            "publication": str(PUBLICATION.publication_id),
            "reference_date": REFERENCE_DATE,
            "account": [CURRENT, SAVINGS],
            "month": month,
        },
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    return read(response.text)


def detail(client: TestClient, month: str, query: str, first: str = "") -> Page:
    """Return the detail page of `query` (`category=…`) from `first` to `month`.

    Without `first`, the detail is of `month` alone.
    """
    response = client.get(
        f"/category?{PINNED}&first_month={first or month}&last_month={month}&{query}"
    )
    assert response.status_code == 200
    return read(response.text)


def test_each_overview_category_links_to_its_detail_in_the_same_pinned_context(
    client: TestClient,
) -> None:
    # February lists Rent and Groceries; each opens its own month detail
    # under the page's pin and selection.
    february = report(client, "2026-02")

    assert (
        february.attributes("category-link-groceries").get("href"),
        february.attributes("category-link-rent").get("href"),
    ) == (
        f"/category?{PINNED}&first_month=2026-02&last_month=2026-02{MODE_STATE}&category=groceries",
        f"/category?{PINNED}&first_month=2026-02&last_month=2026-02{MODE_STATE}&category=rent",
    )


def test_a_category_detail_answers_an_address_naming_a_range_of_months(
    client: TestClient,
) -> None:
    # report-contract.md, "Spending detail": groceries, 2026-01 to 2026-02.
    response = client.get(
        f"/category?{PINNED}&first_month=2026-01&last_month=2026-02&category=groceries"
    )
    assert response.status_code == 200, (
        "a first_month/last_month detail address was refused"
    )

    assert read(response.text).text_of("detail-spending") == "1.362,50 kr."


def test_a_category_detail_shows_its_total_and_the_rows_behind_it(
    client: TestClient,
) -> None:
    # February groceries: the 120.00 Refund, then the 640.00 purchase, newest
    # first and in the spending sign, adding up to the overview's 520.00.
    groceries = detail(client, "2026-02", "category=groceries")

    assert (
        groceries.text_of("detail-title"),
        groceries.text_of("detail-spending"),
        groceries.text_of("detail-rows"),
    ) == (
        "Groceries, februar 2026",
        "520,00 kr.",
        (
            "Dato Tekst Klassificeret af Kategori Gruppe Konto Beløb"
            " 12.02.2026 GROCERIES r-groceries Groceries Food Joint current"
            " \N{MINUS SIGN}120,00 kr."
            " 02.02.2026 GROCERIES r-groceries Groceries Food Joint current"
            " 640,00 kr."
        ),
    )


def test_a_detail_row_names_its_rule_category_and_group(tmp_path: Path) -> None:
    # February's groceries, current-05, decided by the rule r-netto rather
    # than its Category's own rule, which still decides the refund, current-06.
    by_rule = Classification("rule", rule_ids=("r-netto",))
    records = replace(
        RECORDS,
        transactions=tuple(
            replace(t, classification=by_rule)
            if t.transaction_id == "current-05"
            else t
            for t in RECORDS.transactions
        ),
    )

    groceries = detail(
        logged_in(tmp_path, records=records), "2026-02", "category=groceries"
    )

    assert groceries.text_of("detail-rows") == (
        "Dato Tekst Klassificeret af Kategori Gruppe Konto Beløb"
        " 12.02.2026 GROCERIES r-groceries Groceries Food Joint current"
        " \N{MINUS SIGN}120,00 kr."
        " 02.02.2026 GROCERIES r-netto Groceries Food Joint current 640,00 kr."
    )


def test_year_to_date_is_a_shortcut_to_the_range_from_january_to_the_last_month(
    client: TestClient,
) -> None:
    # presentation-layer.md, "Selection Panel": "År til dato" sets the range to
    # January through its last month; through February it adds January's
    # 842.50: 1,362.50. "Måned" is the last month alone.
    def groceries(first: str, last: str) -> str:
        return (
            f"/category?{PINNED}&first_month={first}&last_month={last}"
            f"{MODE_STATE}&category=groceries"
        )

    year = detail(client, "2026-02", "category=groceries", first="2026-01")
    spring = detail(client, "2026-03", "category=groceries", first="2026-02")
    february = detail(client, "2026-02", "category=groceries")

    assert (
        february.attributes("shortcut-month").get("aria-current"),
        february.attributes("shortcut-year-to-date").get("aria-current"),
    ) == ("page", None), "'Måned' is not marked current on a single month"
    assert (
        year.text_of("detail-spending"),
        year.attributes("shortcut-month").get("href"),
        year.attributes("shortcut-year-to-date").get("href"),
        year.attributes("shortcut-month").get("aria-current"),
        year.attributes("shortcut-year-to-date").get("aria-current"),
        spring.attributes("shortcut-year-to-date").get("href"),
        spring.attributes("shortcut-month").get("aria-current"),
        spring.attributes("shortcut-year-to-date").get("aria-current"),
    ) == (
        "1.362,50 kr.",
        groceries("2026-02", "2026-02"),
        groceries("2026-01", "2026-02"),
        None,
        "page",
        groceries("2026-01", "2026-03"),
        None,
        None,
    ), "'År til dato' is not a link to the range from January to the last month"


def test_year_to_date_starts_at_the_first_selectable_month_when_that_is_later(
    tmp_path: Path,
) -> None:
    # report-contract.md, ReportContext rule 4: no month before the earliest
    # snapshot month can be selected. Here the snapshots start in March, so
    # January would be refused; "År til dato" through April starts in March.
    from_march = replace(
        RECORDS,
        monthly_balances=tuple(
            snapshot
            for snapshot in RECORDS.monthly_balances
            if snapshot.month >= ReportingMonth(2026, 3)
        ),
    )
    client = logged_in(tmp_path, records=from_march)
    april = detail(client, "2026-04", "category=rent")
    link = april.attributes("shortcut-year-to-date").get("href") or ""

    assert (link, read(client.get(link).text).text_of("detail-failure")) == (
        (
            f"/category?{PINNED}&first_month=2026-03&last_month=2026-04"
            f"{MODE_STATE}&category=rent"
        ),
        None,
    ), "'År til dato' links to a month before the first selectable month"


def test_a_category_detail_links_its_whole_group_in_the_same_range(
    client: TestClient,
) -> None:
    rent = detail(client, "2026-04", "category=rent", first="2026-01")

    assert (
        rent.text_of("group-link"),
        rent.attributes("group-link").get("href"),
    ) == (
        "Hele Housing",
        (
            f"/category?{PINNED}&first_month=2026-01&last_month=2026-04{MODE_STATE}"
            "&group=housing"
        ),
    )


def test_a_group_detail_names_each_rows_category_and_adds_up_the_group(
    client: TestClient,
) -> None:
    # April housing year to date: rent, utilities and rent, 18,000.00.
    housing = detail(client, "2026-04", "group=housing", first="2026-01")

    assert (
        housing.text_of("detail-title"),
        housing.text_of("detail-spending"),
        housing.text_of("detail-rows"),
        housing.text_of("group-link"),
    ) == (
        "Housing, januar\N{EN DASH}april 2026",
        "18.000,00 kr.",
        (
            "Dato Tekst Klassificeret af Kategori Gruppe Konto Beløb"
            " 01.04.2026 RENT r-rent Rent Housing Joint current"
            " 8.500,00 kr."
            " 20.03.2026 UTILITIES r-utilities Utilities Housing Joint current"
            " 1.000,00 kr."
            " 02.02.2026 RENT r-rent Rent Housing Joint current"
            " 8.500,00 kr."
        ),
        None,
    )


def test_leaving_a_detail_returns_to_the_same_overview_with_the_same_figure(
    client: TestClient,
) -> None:
    # The way back keeps the pin, accounts and month, and the overview it
    # opens shows the month detail's own figure: Groceries 520.00.
    groceries = detail(client, "2026-02", "category=groceries")
    back = groceries.attributes("back-to-overview").get("href")
    overview = client.get(back or "/")

    assert (back, overview.status_code) == (
        f"/?{PINNED}&first_month=2026-02&last_month=2026-02{MODE_STATE}",
        200,
    )
    assert groceries.text_of("detail-spending") == "520,00 kr."
    assert (read(overview.text).text_of("categories") or "").endswith(
        f"Groceries {groceries.text_of('detail-spending')}"
    )


def test_a_detail_names_each_incomplete_month_of_its_range_by_account(
    client: TestClient,
) -> None:
    # February year to date: Joint current's January and February and Joint
    # savings' January are partial. Neither month can still change.
    year = detail(client, "2026-02", "category=groceries", first="2026-01")

    assert (year.text_of("coverage-note"), year.text_of("provisional-label")) == (
        (
            "Tallene mangler noget fra Joint current (januar 2026, februar 2026)"
            " og Joint savings (januar 2026)."
        ),
        None,
    )


def test_a_detail_whose_range_can_still_change_is_labelled_provisional(
    client: TestClient,
) -> None:
    # May is the current month, and its bookings are not settled.
    may = detail(client, "2026-05", "category=groceries", first="2026-01")

    assert may.text_of("provisional-label") == "Foreløbige tal"


@pytest.mark.parametrize(
    ("address", "said"),
    [
        (
            f"/category?{PINNED}&first_month=2026-02&last_month=2026-02&category=homeware",
            "Kategorien findes ikke i disse tal.",
        ),
        (
            f"/category?{PINNED}&first_month=2026-02&last_month=2026-02&group=income",
            "Kategorien findes ikke i disse tal.",
        ),
        (
            f"/category?{PINNED}&first_month=2026-02&last_month=2026-02&category=salary",
            "Kategorien findes ikke i disse tal.",
        ),
        (
            f"/category?{PINNED}&first_month=2026-06&last_month=2026-06&category=groceries",
            "Den valgte måned ligger uden for de måneder, der kan vælges.",
        ),
        (
            (
                "/category?publication=9&reference_date=2026-05-14"
                f"&account={CURRENT}&first_month=2026-02&last_month=2026-02&category=groceries"
            ),
            "Disse tal findes ikke længere.",
        ),
    ],
)
def test_a_detail_that_cannot_be_shown_says_why_in_danish(
    client: TestClient, address: str, said: str
) -> None:
    response = client.get(address)
    page = read(response.text)

    assert response.status_code == 200
    assert said in (page.text_of("detail-failure") or "")
    assert page.text_of("detail-spending") is None


def test_a_detail_without_data_shows_its_figure_as_unknown_and_no_rows(
    client: TestClient,
) -> None:
    # June on reference date 2026-06-03: both accounts' June is no_data.
    response = client.get(
        "/category?publication=1&reference_date=2026-06-03"
        f"&account={CURRENT}&account={SAVINGS}&first_month=2026-06&last_month=2026-06"
        "&category=groceries"
    )
    june = read(response.text)

    assert (june.text_of("detail-spending"), june.text_of("detail-rows")) == (
        "Ingen data endnu",
        "Dato Tekst Klassificeret af Kategori Gruppe Konto Beløb",
    )


def test_a_year_to_date_detail_is_headed_with_its_whole_period(
    client: TestClient,
) -> None:
    # The year to date through February covers January and February.
    year = detail(client, "2026-02", "category=groceries", first="2026-01")

    assert year.text_of("detail-title") == "Groceries, januar\N{EN DASH}februar 2026"


def test_a_detail_of_a_superseded_publication_offers_the_newer_figures(
    tmp_path: Path,
) -> None:
    # Publication 2 is current, so a detail pinned to 1 says newer figures exist.
    older = read(
        logged_in(tmp_path, publications=2)
        .get(
            f"/category?{PINNED}&first_month=2026-02&last_month=2026-02&category=groceries"
        )
        .text
    )

    assert (
        older.text_of("newer-figures"),
        older.attributes("newer-figures").get("href"),
        older.text_of("detail-spending"),
    ) == ("Hent de nyeste tal", "/", "520,00 kr.")


@pytest.mark.parametrize(
    "subject",
    ["", "&category=groceries&group=food"],
    ids=["neither", "both"],
)
def test_a_detail_address_must_name_exactly_one_category_or_group(
    client: TestClient, subject: str
) -> None:
    response = client.get(
        f"/category?{PINNED}&first_month=2026-02&last_month=2026-02{subject}"
    )

    assert response.status_code == 400
    assert read(response.text).text_of("detail-spending") is None


def test_two_accounts_sharing_a_name_keep_their_own_incomplete_months(
    tmp_path: Path,
) -> None:
    # Both accounts are called "Joint current": each still lists its own months.
    same_name = replace(
        RECORDS,
        accounts=tuple(
            replace(account, display_name="Joint current")
            for account in RECORDS.accounts
        ),
    )
    year = read(
        logged_in(tmp_path, records=same_name)
        .get(
            f"/category?{PINNED}&first_month=2026-01&last_month=2026-02&category=groceries"
        )
        .text
    )

    assert year.text_of("coverage-note") == (
        "Tallene mangler noget fra Joint current (januar 2026, februar 2026)"
        " og Joint current (januar 2026)."
    )


def test_a_detail_with_no_accounts_selected_asks_for_one(client: TestClient) -> None:
    response = client.get(
        f"/category?publication=1&reference_date={REFERENCE_DATE}"
        "&first_month=2026-02&last_month=2026-02&category=groceries"
    )

    assert "Vælg mindst én konto." in (
        read(response.text).text_of("detail-failure") or ""
    )
