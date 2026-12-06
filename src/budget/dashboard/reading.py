# Copyright 2026 Therkel
"""Reading the overview a pinned selection asks for, which several pages show."""

from collections.abc import Collection
from datetime import date

from jinja2.environment import TemplateModule

from budget.analytics import (
    HouseholdReports,
    InvalidSelectionError,
    MonthlyOverview,
    PublicationUnavailableError,
    ReportContext,
)
from budget.dashboard.display.months import MonthRange, parse_month
from budget.dashboard.features import Dashboard
from budget.dashboard.features.errors import failure_fragment
from budget.gold.store import GoldStore


def range_context(
    pin: tuple[int, date], accounts: Collection[str], months: MonthRange
) -> ReportContext:
    """Return the context a pinned selection names, used exactly as sent.

    Raise `InvalidSelectionError` for a month that names no calendar month.
    """
    publication_id, reference_date = pin
    return ReportContext(
        publication_id=publication_id,
        account_ids=frozenset(accounts),
        first_month=parse_month(months.first),
        last_month=parse_month(months.last),
        reference_date=reference_date,
    )


def read_overview(
    dashboard: Dashboard,
    pin: tuple[int, date],
    accounts: Collection[str],
    months: MonthRange,
) -> MonthlyOverview | TemplateModule:
    """Return the overview a selection asks for, or a fragment saying why not.

    The pinned context is used exactly as the page sent it: never re-resolved.
    """
    try:
        context = range_context(pin, accounts, months)
        with GoldStore(dashboard.profile, read_only=True) as store:
            return HouseholdReports(store).monthly_overview(context)
    except (InvalidSelectionError, PublicationUnavailableError) as error:
        return failure_fragment(dashboard, error)
