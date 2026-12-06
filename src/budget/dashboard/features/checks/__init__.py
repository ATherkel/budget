# Copyright 2026 Therkel
"""Avanceret's Kontrol tab: the trust diagnostics of one selection.

The report includes `checks/checks.html` in place when its tab is Kontrol.
"""

from collections.abc import Collection
from datetime import date
from pathlib import Path

from jinja2.environment import TemplateModule

from budget.analytics import (
    Diagnostics,
    HouseholdReports,
    InvalidSelectionError,
    PublicationUnavailableError,
)
from budget.dashboard.display.months import MonthRange
from budget.dashboard.features import Dashboard, Feature
from budget.dashboard.features.errors import failure_fragment
from budget.dashboard.reading import range_context
from budget.gold.store import GoldStore


def read_diagnostics(
    dashboard: Dashboard,
    pin: tuple[int, date],
    accounts: Collection[str],
    months: MonthRange,
) -> Diagnostics | TemplateModule:
    """Return the diagnostics of a pinned selection, or a failure fragment."""
    try:
        context = range_context(pin, accounts, months)
        with GoldStore(dashboard.profile, read_only=True) as store:
            return HouseholdReports(store).diagnostics(context)
    except (InvalidSelectionError, PublicationUnavailableError) as error:
        return failure_fragment(dashboard, error)


def _register(_dashboard: Dashboard) -> None:
    """Add no routes: the report renders the tab in place."""


CHECKS = Feature(folder=Path(__file__).parent, register=_register)
