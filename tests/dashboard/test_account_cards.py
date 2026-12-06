# Copyright 2026 Therkel
"""Detaljer's Ind and Ud per account, rendered through the one card macro.

Expected values are the Gold worked example's tables in
`tests/gold/worked_example.py`; the dashboard is driven in-process.
"""

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from budget.analytics import ReportContext, account_activity
from budget.dashboard.features.report.account_cards import account_cards
from budget.gold import Classification, ReportingMonth
from tests.analytics.test_monthly_overview import LATER_GOLD, NEW
from tests.dashboard.pages import Disclosure, Page, read
from tests.dashboard.test_summary_cards import (
    CARDS,
    TRANSFER_MATCH,
    _logged_in,
)
from tests.gold.worked_example import CURRENT, PUBLICATION, RECORDS, SAVINGS


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return _logged_in(tmp_path)


def _details(client: TestClient, month: str, account: str = CURRENT) -> Page:
    response = client.get(
        "/report",
        params={
            "publication": str(PUBLICATION.publication_id),
            "reference_date": "2026-05-14",
            "account": [account],
            "month": month,
            "mode": "advanced",
            "tab": "details",
        },
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    return read(response.text)


def test_an_account_row_names_its_rule_category_and_group(tmp_path: Path) -> None:
    # February's groceries, current-05, decided by the rule r-netto rather
    # than its Category's own rule.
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

    page = _details(_logged_in(tmp_path, records), "2026-02")

    netto = [
        row
        for row in page.disclosures[f"activity-out-{CURRENT}-card"].rows
        if row[-1] == "\N{MINUS SIGN}640,00 kr."
    ]
    assert netto == [
        (
            "02.02.2026",
            "GROCERIES",
            "r-netto",
            "Groceries",
            "Food",
            "Udgift",
            "\N{MINUS SIGN}640,00 kr.",
        )
    ]


def test_each_account_shows_its_ind_and_ud_as_cards_of_their_rows(
    client: TestClient,
) -> None:
    # January's current rows: +25,000.00 salary, -3,000.00 transfer to savings
    # and -842.50 groceries; the transfer counts toward Ud.
    page = _details(client, "2026-01")

    assert (
        page.disclosures.get(f"activity-in-{CURRENT}-card"),
        page.disclosures.get(f"activity-out-{CURRENT}-card"),
    ) == (
        Disclosure(
            open=False,
            summary="Ind +25.000,00 kr.",
            rows=[
                (
                    "14.01.2026",
                    "SALARY",
                    "r-salary",
                    "Salary",
                    "Income",
                    "Indtægt",
                    "+25.000,00 kr.",
                )
            ],
        ),
        Disclosure(
            open=False,
            summary="Ud \N{MINUS SIGN}3.842,50 kr.",
            rows=[
                (
                    "28.01.2026",
                    "GROCERIES",
                    "r-groceries",
                    "Groceries",
                    "Food",
                    "Udgift",
                    "\N{MINUS SIGN}842,50 kr.",
                ),
                (
                    "20.01.2026",
                    "TRANSFER",
                    *TRANSFER_MATCH,
                    "Overførsel, parret med Joint savings den 20.01.2026",
                    "\N{MINUS SIGN}3.000,00 kr.",
                ),
            ],
        ),
    )


def test_a_quiet_month_says_so_in_each_card(client: TestClient) -> None:
    # report-contract.md, "March, joint-savings only: a confirmed quiet month".
    page = _details(client, "2026-03", SAVINGS)

    assert (
        page.disclosures.get(f"activity-in-{SAVINGS}-card"),
        page.disclosures.get(f"activity-out-{SAVINGS}-card"),
    ) == (
        Disclosure(
            open=False, summary="Ind 0,00 kr.", rows=[("Ingen penge ind i måneden.",)]
        ),
        Disclosure(
            open=False, summary="Ud 0,00 kr.", rows=[("Ingen penge ud i måneden.",)]
        ),
    )


def test_an_account_without_data_reads_unknown_in_each_card() -> None:
    # new-current was never imported: its March has no evidence at all.
    context = ReportContext(
        publication_id=PUBLICATION.publication_id,
        account_ids=frozenset((NEW,)),
        first_month=ReportingMonth(2026, 3),
        last_month=ReportingMonth(2026, 3),
        reference_date=date(2026, 5, 14),
    )
    [account] = account_activity(LATER_GOLD, context, is_current=True).accounts
    page = read(CARDS.render(cards=account_cards(account, (), "DKK")))

    assert (
        page.disclosures.get(f"activity-in-{NEW}-card"),
        page.disclosures.get(f"activity-out-{NEW}-card"),
    ) == (
        Disclosure(
            open=False, summary="Ind Ingen data endnu", rows=[("Ingen data endnu.",)]
        ),
        Disclosure(
            open=False, summary="Ud Ingen data endnu", rows=[("Ingen data endnu.",)]
        ),
    )
