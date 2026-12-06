# Copyright 2026 Therkel
"""The monthly overview of `report-contract.md`, over the Gold worked example (#179).

Every expected value is copied from the contract's worked examples, not
derived from the code under test.
"""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from unittest.mock import ANY

from budget.analytics import (
    AccountMonth,
    AccountMonthCoverage,
    AccountMonthStatus,
    CategorySpending,
    MoneyInOut,
    MonthlyOverview,
    Provisional,
    ReportContext,
    ReportCoverage,
    ReportPublication,
    monthly_overview,
)
from budget.gold import (
    Coverage,
    GoldAccount,
    GoldCategoryAllocation,
    GoldRecords,
    GoldResult,
    GoldTransaction,
    MonthlyBalanceSnapshot,
    ReportingMonth,
    first_day,
)
from tests.gold.worked_example import CURRENT, PUBLICATION, RECORDS, SAVINGS

GOLD = GoldResult(PUBLICATION, RECORDS)
REFERENCE_DATE = date(2026, 5, 14)

# The contract's "later account": first booked transaction on 2026-04-03.
PERSON = "person-current"
# An account in accounts.toml that has never been imported: no managed period.
NEW = "new-current"


def _account(account_id: str, name: str, *, imported: bool) -> GoldAccount:
    return GoldAccount(
        account_id=account_id,
        display_name=name,
        account_type="current",
        owner_id="person" if account_id == PERSON else "household",
        currency="DKK",
        closed_on=None,
        coverage_start=date(2026, 4, 1) if imported else None,
        evidence_through=date(2026, 5, 8) if imported else None,
    )


def _person_row(
    month: int, coverage: Coverage, *, settled: bool
) -> MonthlyBalanceSnapshot:
    return MonthlyBalanceSnapshot(
        account_id=PERSON,
        month=ReportingMonth(2026, month),
        opening_balance=Decimal("1000.00") if month == 4 else None,
        closing_balance=Decimal("800.00") if month == 4 else None,
        coverage=coverage,
        late_bookings_settled=settled,
    )


LATER_GOLD = GoldResult(
    PUBLICATION,
    GoldRecords(
        accounts=(
            *RECORDS.accounts,
            _account(PERSON, "Person current", imported=True),
            _account(NEW, "New current", imported=False),
        ),
        categories=RECORDS.categories,
        transactions=(
            *RECORDS.transactions,
            GoldTransaction(
                transaction_id="person-01",
                account_id=PERSON,
                transaction_date=date(2026, 4, 3),
                account_sequence=1,
                amount=Decimal("-200.00"),
                description="GROCERIES",
                transaction_type="expense",
                transfer_group_id=None,
                balance_after=Decimal("800.00"),
                balance_check="opening",
            ),
        ),
        category_allocations=(
            *RECORDS.category_allocations,
            GoldCategoryAllocation(
                allocation_id="person-01/groceries",
                transaction_id="person-01",
                account_id=PERSON,
                transaction_date=date(2026, 4, 3),
                category_id="groceries",
                amount=Decimal("-200.00"),
            ),
        ),
        monthly_balances=(
            *RECORDS.monthly_balances,
            _person_row(4, "complete", settled=True),
            _person_row(5, "partial", settled=False),
        ),
    ),
)
P1 = ReportPublication(
    publication_id=1,
    kind="pipeline",
    label=None,
    known_at=PUBLICATION.known_at,
    is_current=True,
)
NONE = MoneyInOut(Decimal("0.00"), Decimal("0.00"), 0)


def _context(
    month: int, *account_ids: str, reference_date: date = REFERENCE_DATE
) -> ReportContext:
    return ReportContext(
        publication_id=1,
        account_ids=frozenset(account_ids or (CURRENT, SAVINGS)),
        first_month=ReportingMonth(2026, month),
        last_month=ReportingMonth(2026, month),
        reference_date=reference_date,
    )


def _coverage(gold: GoldResult, context: ReportContext) -> ReportCoverage:
    return monthly_overview(gold, context, is_current=True).coverage


def test_february_nets_the_refund_and_names_the_partial_account() -> None:
    context = _context(2)

    assert monthly_overview(GOLD, context, is_current=True) == MonthlyOverview(
        context=context,
        publication=P1,
        currency="DKK",
        income=Decimal("25000.00"),
        expenses=Decimal("9020.00"),
        net_cash_flow=Decimal("15980.00"),
        savings_rate=Decimal("0.6392"),
        categories=(
            CategorySpending("rent", "Rent", "housing", "Housing", Decimal("8500.00")),
            CategorySpending(
                "groceries", "Groceries", "food", "Food", Decimal("520.00")
            ),
        ),
        unclassified=NONE,
        adjustments=NONE,
        # test_overview_movements.py pins the movements.
        movements=ANY,
        coverage=ReportCoverage(
            status="partial",
            account_months=(
                AccountMonthCoverage(
                    CURRENT, "Joint current", ReportingMonth(2026, 2), "partial"
                ),
            ),
        ),
        provisional=None,
    )


def _month(
    account_id: str, name: str, month: int, status: AccountMonthStatus
) -> AccountMonthCoverage:
    return AccountMonthCoverage(account_id, name, ReportingMonth(2026, month), status)


def test_a_month_before_an_account_existed_never_makes_coverage_partial() -> None:
    # report-contract.md, "A later account: outside_history".
    assert _coverage(LATER_GOLD, _context(2, SAVINGS, PERSON)) == ReportCoverage(
        status="complete",
        account_months=(_month(PERSON, "Person current", 2, "outside_history"),),
    )


def test_evidence_for_one_account_but_not_another_is_partial() -> None:
    # joint-savings is complete in March; new-current was never imported.
    assert _coverage(LATER_GOLD, _context(3, SAVINGS, NEW)) == ReportCoverage(
        status="partial",
        account_months=(_month(NEW, "New current", 3, "no_data"),),
    )


def test_a_quiet_month_with_every_account_complete_is_complete() -> None:
    # report-contract.md, "March, joint-savings only: a confirmed quiet month".
    assert _coverage(GOLD, _context(3, SAVINGS)) == ReportCoverage(
        status="complete", account_months=()
    )


def test_a_month_after_the_latest_published_month_is_no_data() -> None:
    # report-contract.md, "June, reference date 2026-06-03: no data".
    context = _context(6, reference_date=date(2026, 6, 3))

    assert _coverage(GOLD, context) == ReportCoverage(
        status="no_data",
        account_months=(
            _month(CURRENT, "Joint current", 6, "no_data"),
            _month(SAVINGS, "Joint savings", 6, "no_data"),
        ),
    )


def test_a_selection_with_no_contributing_account_month_is_no_data() -> None:
    # person-current alone, before its history starts: nothing contributes.
    assert _coverage(LATER_GOLD, _context(2, PERSON)) == ReportCoverage(
        status="no_data",
        account_months=(_month(PERSON, "Person current", 2, "outside_history"),),
    )


def test_a_partial_account_stays_partial_beside_one_without_history() -> None:
    assert _coverage(LATER_GOLD, _context(2, CURRENT, PERSON)) == ReportCoverage(
        status="partial",
        account_months=(
            _month(CURRENT, "Joint current", 2, "partial"),
            _month(PERSON, "Person current", 2, "outside_history"),
        ),
    )


def test_no_evidence_stays_no_data_beside_an_account_without_history() -> None:
    assert _coverage(LATER_GOLD, _context(2, NEW, PERSON)) == ReportCoverage(
        status="no_data",
        account_months=(
            _month(NEW, "New current", 2, "no_data"),
            _month(PERSON, "Person current", 2, "outside_history"),
        ),
    )


def test_partial_evidence_beside_no_evidence_is_partial() -> None:
    assert _coverage(LATER_GOLD, _context(2, CURRENT, NEW)) == ReportCoverage(
        status="partial",
        account_months=(
            _month(CURRENT, "Joint current", 2, "partial"),
            _month(NEW, "New current", 2, "no_data"),
        ),
    )


def test_a_month_with_no_evidence_reports_every_figure_as_unknown() -> None:
    # report-contract.md, "June, reference date 2026-06-03: no data".
    context = _context(6, reference_date=date(2026, 6, 3))

    assert monthly_overview(GOLD, context, is_current=True) == MonthlyOverview(
        context=context,
        publication=P1,
        currency="DKK",
        income=None,
        expenses=None,
        net_cash_flow=None,
        savings_rate=None,
        categories=(),
        unclassified=None,
        adjustments=None,
        movements=None,
        coverage=ReportCoverage(
            status="no_data",
            account_months=(
                _month(CURRENT, "Joint current", 6, "no_data"),
                _month(SAVINGS, "Joint savings", 6, "no_data"),
            ),
        ),
        provisional=Provisional(
            reasons=frozenset({"current_month", "late_bookings_unsettled"}),
            unsettled=(
                AccountMonth(CURRENT, "Joint current", ReportingMonth(2026, 6)),
                AccountMonth(SAVINGS, "Joint savings", ReportingMonth(2026, 6)),
            ),
        ),
    )


def _zero_report(context: ReportContext, coverage: ReportCoverage) -> MonthlyOverview:
    """A report whose evidence shows no money moving."""
    return MonthlyOverview(
        context=context,
        publication=P1,
        currency="DKK",
        income=Decimal("0.00"),
        expenses=Decimal("0.00"),
        net_cash_flow=Decimal("0.00"),
        savings_rate=None,
        categories=(),
        unclassified=NONE,
        adjustments=NONE,
        movements=ANY,
        coverage=coverage,
        provisional=None,
    )


def test_march_reports_unclassified_money_and_no_rate_without_income() -> None:
    # report-contract.md, "March: non-positive income and Unclassified money".
    context = _context(3)

    assert monthly_overview(GOLD, context, is_current=True) == MonthlyOverview(
        context=context,
        publication=P1,
        currency="DKK",
        income=Decimal("0.00"),
        expenses=Decimal("1000.00"),
        net_cash_flow=Decimal("-1000.00"),
        savings_rate=None,
        categories=(
            CategorySpending(
                "utilities", "Utilities", "housing", "Housing", Decimal("1000.00")
            ),
        ),
        unclassified=MoneyInOut(Decimal("0.00"), Decimal("-450.00"), 1),
        adjustments=NONE,
        movements=ANY,
        coverage=ReportCoverage(
            status="partial",
            account_months=(_month(CURRENT, "Joint current", 3, "partial"),),
        ),
        provisional=None,
    )


def _range(first: int, last: int, *account_ids: str) -> ReportContext:
    return replace(
        _context(last, *account_ids), first_month=ReportingMonth(2026, first)
    )


def test_a_range_sums_the_figures_of_every_month_in_it() -> None:
    # report-contract.md, "February through March: a range".
    report = monthly_overview(GOLD, _range(2, 3), is_current=True)

    assert (
        report.income,
        report.expenses,
        report.net_cash_flow,
        report.savings_rate,
        report.categories,
        report.unclassified,
    ) == (
        Decimal("25000.00"),
        Decimal("10020.00"),
        Decimal("14980.00"),
        Decimal("0.5992"),
        (
            CategorySpending("rent", "Rent", "housing", "Housing", Decimal("8500.00")),
            CategorySpending(
                "utilities", "Utilities", "housing", "Housing", Decimal("1000.00")
            ),
            CategorySpending(
                "groceries", "Groceries", "food", "Food", Decimal("520.00")
            ),
        ),
        MoneyInOut(Decimal("0.00"), Decimal("-450.00"), 1),
    )


def test_a_range_lists_every_incomplete_account_month_in_it() -> None:
    # The spending detail example, groceries 2026-01 to 2026-02, names
    # joint-current 01 and 02 and joint-savings 01; the February and March
    # examples leave joint-savings complete and add joint-current 03.
    assert _coverage(GOLD, _range(1, 3)) == ReportCoverage(
        status="partial",
        account_months=(
            _month(CURRENT, "Joint current", 1, "partial"),
            _month(CURRENT, "Joint current", 2, "partial"),
            _month(CURRENT, "Joint current", 3, "partial"),
            _month(SAVINGS, "Joint savings", 1, "partial"),
        ),
    )


def test_a_range_lists_the_movements_of_every_month_in_it() -> None:
    report = monthly_overview(GOLD, _range(1, 3), is_current=True)

    assert report.movements is not None
    assert {
        row.transaction_date.month for group in report.movements for row in group.rows
    } == {1, 2, 3}


def _two_months_earlier(day: date) -> date:
    month = ReportingMonth.of(day)
    earlier = ReportingMonth(
        month.year - (month.month <= 2), (month.month - 3) % 12 + 1
    )
    # Every month has a 28th; a later day only needs to stay in its month.
    return date(earlier.year, earlier.month, min(day.day, 28))


def _earlier_gold() -> GoldResult:
    """The worked example moved two months back: 2026-01 becomes 2025-11."""
    move = _two_months_earlier
    return GoldResult(
        PUBLICATION,
        replace(
            RECORDS,
            accounts=tuple(
                replace(
                    a,
                    coverage_start=a.coverage_start and move(a.coverage_start),
                    evidence_through=a.evidence_through and move(a.evidence_through),
                )
                for a in RECORDS.accounts
            ),
            transactions=tuple(
                replace(t, transaction_date=move(t.transaction_date))
                for t in RECORDS.transactions
            ),
            category_allocations=tuple(
                replace(a, transaction_date=move(a.transaction_date))
                for a in RECORDS.category_allocations
            ),
            monthly_balances=tuple(
                replace(r, month=ReportingMonth.of(move(first_day(r.month))))
                for r in RECORDS.monthly_balances
            ),
        ),
    )


def test_a_range_across_new_year_sums_every_month_in_it() -> None:
    gold = _earlier_gold()
    months = [
        ReportingMonth(2025, 11),
        ReportingMonth(2025, 12),
        ReportingMonth(2026, 1),
        ReportingMonth(2026, 2),
    ]

    def context(first: ReportingMonth, last: ReportingMonth) -> ReportContext:
        return replace(
            _context(5, reference_date=date(2026, 3, 14)),
            first_month=first,
            last_month=last,
        )

    report = monthly_overview(gold, context(months[0], months[-1]), is_current=True)

    singles = [monthly_overview(gold, context(m, m), is_current=True) for m in months]
    assert all(s.coverage.status != "no_data" for s in singles)
    assert (report.income, report.expenses, report.net_cash_flow) == (
        sum(s.income or Decimal(0) for s in singles),
        sum(s.expenses or Decimal(0) for s in singles),
        sum(s.net_cash_flow or Decimal(0) for s in singles),
    )
    # The worked example's February income, now in 2025-12.
    assert report.income is not None
    assert report.income >= Decimal("25000.00")
    assert {m.month for m in report.coverage.account_months} == set(months[:3])


def test_may_is_provisional_and_its_zero_activity_is_not_a_confirmed_zero() -> None:
    # report-contract.md, "May: current month, no activity yet".
    context = _context(5)
    partial_may = ReportCoverage(
        status="partial",
        account_months=(
            _month(CURRENT, "Joint current", 5, "partial"),
            _month(SAVINGS, "Joint savings", 5, "partial"),
        ),
    )
    provisional = Provisional(
        reasons=frozenset({"current_month", "late_bookings_unsettled"}),
        unsettled=(
            AccountMonth(CURRENT, "Joint current", ReportingMonth(2026, 5)),
            AccountMonth(SAVINGS, "Joint savings", ReportingMonth(2026, 5)),
        ),
    )

    report = monthly_overview(GOLD, context, is_current=True)

    assert report == replace(
        _zero_report(context, partial_may), provisional=provisional
    )


def test_a_quiet_month_is_a_known_zero_only_under_complete_coverage() -> None:
    # report-contract.md, "March, joint-savings only: a confirmed quiet month".
    context = _context(3, SAVINGS)

    assert monthly_overview(GOLD, context, is_current=True) == _zero_report(
        context, ReportCoverage(status="complete", account_months=())
    )


def test_offsetting_unclassified_money_never_nets_to_zero() -> None:
    offsetting = tuple(
        GoldTransaction(
            transaction_id=f"current-offset-{amount}",
            account_id=CURRENT,
            transaction_date=date(2026, 4, 10),
            account_sequence=100 + index,
            amount=Decimal(amount),
            description="UNKNOWN",
            transaction_type="unknown",
            transfer_group_id=None,
            balance_after=None,
            balance_check="missing_balance",
        )
        for index, amount in enumerate(("300.00", "-300.00"))
    )
    gold = GoldResult(
        PUBLICATION,
        replace(RECORDS, transactions=(*RECORDS.transactions, *offsetting)),
    )

    report = monthly_overview(gold, _context(4, CURRENT), is_current=True)

    assert report.unclassified == MoneyInOut(Decimal("300.00"), Decimal("-300.00"), 2)
    assert (report.income, report.expenses) == (
        Decimal("25000.00"),
        Decimal("8500.00"),
    )


def test_an_account_never_imported_never_makes_a_month_provisional() -> None:
    report = monthly_overview(LATER_GOLD, _context(3, SAVINGS, NEW), is_current=True)

    assert report.provisional is None


def test_the_report_says_when_its_publication_is_no_longer_current() -> None:
    report = monthly_overview(GOLD, _context(2), is_current=False)

    assert report.publication == replace(P1, is_current=False)


def test_a_reversed_income_payment_gives_negative_income_and_no_rate() -> None:
    # An income-direction Refund is negative (Gold contract invariant 3).
    reversal = GoldTransaction(
        transaction_id="savings-reversal",
        account_id=SAVINGS,
        transaction_date=date(2026, 3, 31),
        account_sequence=100,
        amount=Decimal("-50.00"),
        description="INTEREST REVERSAL",
        transaction_type="refund",
        transfer_group_id=None,
        balance_after=Decimal("52950.00"),
        balance_check="consistent",
    )
    allocation = GoldCategoryAllocation(
        allocation_id="savings-reversal/interest",
        transaction_id="savings-reversal",
        account_id=SAVINGS,
        transaction_date=date(2026, 3, 31),
        category_id="interest",
        amount=Decimal("-50.00"),
    )
    gold = GoldResult(
        PUBLICATION,
        replace(
            RECORDS,
            transactions=(*RECORDS.transactions, reversal),
            category_allocations=(*RECORDS.category_allocations, allocation),
        ),
    )

    report = monthly_overview(gold, _context(3, SAVINGS), is_current=True)

    assert (report.income, report.expenses, report.savings_rate) == (
        Decimal("-50.00"),
        Decimal("0.00"),
        None,
    )
    assert report.categories == ()


def test_a_transfer_leg_changes_no_figure_whichever_account_is_selected() -> None:
    # Gold contract invariant 8. In January T1 moves 3,000.00 from joint-current
    # to joint-savings; one account alone holds a single leg, which cannot cancel.
    current = monthly_overview(GOLD, _context(1, CURRENT), is_current=True)
    savings = monthly_overview(GOLD, _context(1, SAVINGS), is_current=True)

    assert (current.income, current.expenses, current.net_cash_flow) == (
        Decimal("25000.00"),
        Decimal("842.50"),
        Decimal("24157.50"),
    )
    assert (savings.income, savings.expenses, savings.net_cash_flow) == (
        Decimal("0.00"),
        Decimal("0.00"),
        Decimal("0.00"),
    )


# An account closed in February 2026, after one booked transaction in January.
CLOSED = "old-current"
CLOSED_GOLD = GoldResult(
    PUBLICATION,
    replace(
        RECORDS,
        accounts=(
            *RECORDS.accounts,
            replace(
                RECORDS.accounts[0],
                account_id=CLOSED,
                display_name="Old current",
                closed_on=date(2026, 2, 27),
                evidence_through=date(2026, 2, 27),
            ),
        ),
        transactions=(
            *RECORDS.transactions,
            GoldTransaction(
                transaction_id="old-01",
                account_id=CLOSED,
                transaction_date=date(2026, 1, 10),
                account_sequence=1,
                amount=Decimal("-100.00"),
                description="UNKNOWN",
                transaction_type="unknown",
                transfer_group_id=None,
                balance_after=Decimal("0.00"),
                balance_check="opening",
            ),
        ),
        monthly_balances=(
            *RECORDS.monthly_balances,
            *(
                MonthlyBalanceSnapshot(
                    account_id=CLOSED,
                    month=ReportingMonth(2026, month),
                    opening_balance=Decimal("100.00")
                    if month == 1
                    else Decimal("0.00"),
                    closing_balance=Decimal("0.00"),
                    coverage="complete",
                    late_bookings_settled=True,
                )
                for month in (1, 2)
            ),
        ),
    ),
)


def test_a_month_after_an_account_closed_is_outside_its_history() -> None:
    # report-contract.md, Coverage: outside_history "after the month it closed".
    report = monthly_overview(
        CLOSED_GOLD, _context(3, SAVINGS, CLOSED), is_current=True
    )

    assert (report.coverage, report.provisional) == (
        ReportCoverage(
            status="complete",
            account_months=(_month(CLOSED, "Old current", 3, "outside_history"),),
        ),
        None,
    )
