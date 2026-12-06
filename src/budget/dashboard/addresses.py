# Copyright 2026 Therkel
"""Dashboard addresses: the pinned report and selection every page carries."""

from dataclasses import dataclass, replace
from datetime import date
from typing import Self
from urllib.parse import urlencode

from pydantic import BaseModel, model_validator

from budget.analytics import MonthlyOverview, ReportContext
from budget.dashboard.display.months import MonthRange
from budget.dashboard.features.view_state import DEFAULT_VIEW, DashboardMode, ViewState


@dataclass(frozen=True)
class PinnedAddress:
    """The report pin and selection carried by a dashboard address."""

    publication_id: int
    reference_date: date
    accounts: tuple[str, ...]
    months: MonthRange


class NamedMonths(BaseModel):
    """The range of months a query string names, if it names any."""

    first_month: str | None = None
    last_month: str | None = None
    # An older address names a single month: a range of that month alone.
    month: str | None = None

    def named_months(self) -> MonthRange | None:
        """Return the range of months this address names, or None."""
        first = self.first_month or self.month or self.last_month
        last = self.last_month or self.month or self.first_month
        if first is None or last is None:
            return None
        return MonthRange(first, last)


class MonthsQuery(NamedMonths):
    """The selected range of months in a pinned page's query string."""

    @model_validator(mode="after")
    def _names_months(self) -> Self:
        """Refuse an address naming no month at all."""
        if self.named_months() is None:
            message = "name first_month and last_month, or month"
            raise ValueError(message)
        return self

    def months(self) -> MonthRange:
        """Return the range of months this address selects."""
        return self.named_months() or MonthRange("", "")


class PinnedQuery(MonthsQuery):
    """Required query parameters shared by pinned report pages."""

    publication: int
    reference_date: date
    account: list[str] = []
    mode: str = "simple"
    tab: str = "overview"
    comparison: str = "amounts"

    def pin(self) -> tuple[int, date]:
        """Return this address's publication and reference date."""
        return (self.publication, self.reference_date)


@dataclass(frozen=True)
class ReportRequest:
    """A report request under one pinned presentation state."""

    pin: tuple[int, date]
    accounts: tuple[str, ...]
    months: MonthRange
    view: ViewState
    active_mode: DashboardMode


def pinned_url(
    address: PinnedAddress,
    path: str = "/",
    *,
    view: ViewState = DEFAULT_VIEW,
) -> str:
    """Return the complete address of `path` for one pinned selection."""
    return f"{path}?" + urlencode(
        [
            ("publication", address.publication_id),
            ("reference_date", address.reference_date.isoformat()),
            *(("account", account) for account in sorted(address.accounts)),
            ("first_month", address.months.first),
            ("last_month", address.months.last),
            ("mode", view.mode),
            ("tab", view.tab),
            ("comparison", view.comparison),
        ]
    )


def answered_address(answered: ReportContext) -> PinnedAddress:
    """Return the pinned address of the context a report answered."""
    return PinnedAddress(
        answered.publication_id,
        answered.reference_date,
        tuple(answered.account_ids),
        MonthRange.of(answered.first_month, answered.last_month),
    )


def answered_url(
    overview_report: MonthlyOverview,
    path: str,
    view: ViewState = DEFAULT_VIEW,
) -> str:
    """Return the address of `path` for the context `overview_report` answers."""
    return pinned_url(answered_address(overview_report.context), path, view=view)


def detail_url(
    answered: ReportContext,
    kind: str,
    subject_id: str,
    *,
    months: MonthRange | None = None,
    view: ViewState = DEFAULT_VIEW,
) -> str:
    """Return the address of one subject's detail under the pinned `answered`.

    `months` replaces the answered range, as a shortcut to another range does.
    """
    address = answered_address(answered)
    if months is not None:
        address = replace(address, months=months)
    page = pinned_url(address, "/category", view=view)
    return f"{page}&" + urlencode([(kind, subject_id)])
