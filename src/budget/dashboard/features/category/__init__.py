# Copyright 2026 Therkel
"""The category page (`/category`): the entries behind one overview figure."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Annotated, Self

from fastapi import Query, Request, Response
from fastapi.responses import HTMLResponse
from jinja2.environment import TemplateModule
from pydantic import Field, model_validator

from budget.analytics import (
    DetailSubject,
    HouseholdReports,
    InvalidSelectionError,
    PublicationUnavailableError,
    ReportContext,
    SpendingDetail,
)
from budget.dashboard.addresses import (
    MonthsQuery,
    answered_address,
    detail_url,
    pinned_url,
)
from budget.dashboard.display.classification import HEADINGS
from budget.dashboard.display.links import SwitchLink, switch_links
from budget.dashboard.display.months import MonthRange, period_label
from budget.dashboard.display.notices import newer_figures
from budget.dashboard.display.text import incomplete_by_account
from budget.dashboard.features import Dashboard, Feature
from budget.dashboard.features.category.display import (
    detail_rows,
    subject_notices,
    trust_notices,
)
from budget.dashboard.features.errors import failure_fragment
from budget.dashboard.features.view_state import ViewState, parse_view_state
from budget.dashboard.reading import range_context
from budget.gold import ReportingMonth
from budget.gold.store import GoldStore


@dataclass(frozen=True)
class DetailRequest:
    """What a detail address asks for, beside the pinned publication and date."""

    accounts: tuple[str, ...]
    months: MonthRange
    subject: DetailSubject
    view: ViewState


def _range_links(
    answered: ReportContext,
    subject: DetailSubject,
    view: ViewState,
    first_selectable: ReportingMonth,
) -> list[SwitchLink]:
    """Return the shortcuts to the last month alone and to the year to date.

    The year to date starts in January, or at `first_selectable` when that is
    later, since no earlier month can be selected. The one whose range the
    page shows is marked as the current page.
    """
    last = answered.last_month
    shortcuts = (
        (MonthRange.of(last, last), "shortcut-month", "Måned"),
        (
            MonthRange.of(max(ReportingMonth(last.year, 1), first_selectable), last),
            "shortcut-year-to-date",
            "År til dato",
        ),
    )
    return switch_links(
        MonthRange.of(answered.first_month, last),
        (
            (
                months,
                link_id,
                detail_url(
                    answered, subject.kind, subject.id, months=months, view=view
                ),
                label,
            )
            for months, link_id, label in shortcuts
        ),
    )


class DetailAddress(MonthsQuery):
    """The query string of a detail page: the pin, the selection and the subject."""

    publication: int
    reference_date: date
    account: list[str] = Field(default_factory=list)
    category: str | None = None
    group: str | None = None
    mode: str = "simple"
    tab: str = "overview"
    comparison: str = "amounts"

    @model_validator(mode="after")
    def _names_one_subject(self) -> Self:
        """Refuse an address naming no subject, or both a Category and a group."""
        if (self.category is None) == (self.group is None):
            message = "name exactly one of category and group"
            raise ValueError(message)
        return self

    def asked(self) -> DetailRequest:
        """Return what the address asks for beside its pin."""
        subject = (
            DetailSubject("category", self.category)
            if self.category is not None
            else DetailSubject("group", self.group or "")
        )
        return DetailRequest(
            tuple(self.account),
            self.months(),
            subject,
            parse_view_state(self.mode, self.tab, self.comparison),
        )


def _read_detail(
    dashboard: Dashboard,
    pin: tuple[int, date],
    request: DetailRequest,
) -> tuple[SpendingDetail, ReportingMonth] | TemplateModule:
    """Return the detail `request` asks for and the first selectable month.

    Or, when the detail cannot be shown, a fragment saying why not.
    """
    try:
        context = range_context(pin, request.accounts, request.months)
        with GoldStore(dashboard.profile, read_only=True) as store:
            reports = HouseholdReports(store)
            return (
                reports.spending_detail(context, request.subject),
                reports.selection_options(*pin).first_month,
            )
    except (InvalidSelectionError, PublicationUnavailableError) as error:
        return failure_fragment(dashboard, error)


def _render_detail(
    dashboard: Dashboard,
    pin: tuple[int, date],
    request: DetailRequest,
) -> str:
    """Render the detail page of one subject under one pinned selection."""
    read_detail = _read_detail(dashboard, pin, request)
    if isinstance(read_detail, TemplateModule):
        page = dashboard.templates.get_template("category/category_failure.html")
        return page.render(failure=read_detail)
    detail_report, first_selectable = read_detail
    answered = detail_report.context
    subject = detail_report.subject
    period = period_label(detail_report.first_month, detail_report.last_month)
    return dashboard.templates.get_template("category/category.html").render(
        detail=detail_report,
        notices=newer_figures(detail_report.publication),
        subject_notices=subject_notices(detail_report),
        trust_notices=trust_notices(detail_report),
        classification_headings=HEADINGS,
        rows=detail_rows(detail_report),
        title=f"{detail_report.name}, {period}",
        shortcut_links=_range_links(answered, subject, request.view, first_selectable),
        group_url=detail_url(
            answered,
            "group",
            detail_report.group_id,
            view=request.view,
        ),
        incomplete=incomplete_by_account(detail_report.coverage),
        overview_url=pinned_url(answered_address(answered), view=request.view),
    )


def _register(dashboard: Dashboard) -> None:
    """Serve the category and group detail page at `/category` to a reader."""

    @dashboard.app.get("/category")
    def category_detail(
        request: Request, address: Annotated[DetailAddress, Query()]
    ) -> Response:
        return dashboard.for_reader(
            request,
            lambda: HTMLResponse(
                _render_detail(
                    dashboard,
                    (address.publication, address.reference_date),
                    address.asked(),
                )
            ),
        )


CATEGORY = Feature(folder=Path(__file__).parent, register=_register)
