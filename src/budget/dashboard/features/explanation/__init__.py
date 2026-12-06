# Copyright 2026 Therkel
"""The explanation page (`/explanation`): one pinned report's trust notes."""

from collections.abc import Collection
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import Query, Request, Response
from fastapi.responses import HTMLResponse
from jinja2.environment import TemplateModule

from budget.dashboard.addresses import PinnedQuery, answered_url
from budget.dashboard.display.months import MonthRange, month_label, period_label
from budget.dashboard.display.text import incomplete_months
from budget.dashboard.features import Dashboard, Feature
from budget.dashboard.features.explanation.display import (
    explanation_notices,
    provisional_reasons,
)
from budget.dashboard.features.view_state import ViewState, parse_view_state
from budget.dashboard.reading import read_overview


def _render_explanation(
    dashboard: Dashboard,
    pin: tuple[int, date],
    accounts: Collection[str],
    months: MonthRange,
    view: ViewState,
) -> str:
    """Render the explanation page of one pinned report's trust notes."""
    overview_report = read_overview(dashboard, pin, accounts, months)
    templates = dashboard.templates
    if isinstance(overview_report, TemplateModule):
        failure = templates.get_template("explanation/explanation_failure.html")
        return failure.render(failure=overview_report)
    page = templates.get_template("explanation/explanation.html")
    answered = overview_report.context
    label = month_label(answered.last_month)
    period = period_label(answered.first_month, answered.last_month)
    return page.render(
        heading=f"Om tallene for {period}",
        overview=overview_report,
        notices=explanation_notices(overview_report, period),
        incomplete_months=incomplete_months(overview_report.coverage),
        provisional_reasons=provisional_reasons(overview_report, label),
        month_label=label,
        report_url=answered_url(overview_report, "/", view),
    )


def _register(dashboard: Dashboard) -> None:
    """Serve the explanation page at `/explanation` to a reader."""

    @dashboard.app.get("/explanation")
    def explanation(
        request: Request,
        address: Annotated[PinnedQuery, Query()],
    ) -> Response:
        return dashboard.for_reader(
            request,
            lambda: HTMLResponse(
                _render_explanation(
                    dashboard,
                    address.pin(),
                    address.account,
                    address.months(),
                    parse_view_state(address.mode, address.tab, address.comparison),
                )
            ),
        )


EXPLANATION = Feature(folder=Path(__file__).parent, register=_register)
