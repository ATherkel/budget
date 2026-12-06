# Copyright 2026 Therkel
"""A live synthetic dashboard that real-browser tests open."""

from dataclasses import dataclass
from datetime import UTC, datetime

from playwright.sync_api import Page, expect

from budget.profiles import Profile
from tests.dashboard.households import HOUSEHOLD_PHRASE

NOW = datetime(2026, 5, 31, 22, 30, tzinfo=UTC)


@dataclass(frozen=True)
class BrowserDashboard:
    """A live dashboard and the synthetic profile behind it."""

    url: str
    profile: Profile


def log_in(page: Page, dashboard: BrowserDashboard) -> None:
    """Log in through the real form and wait for the overview."""
    page.goto(f"{dashboard.url}/login")
    page.get_by_label("Adgangskode").fill(HOUSEHOLD_PHRASE)
    page.get_by_role("button", name="Log ind").click()
    expect(page.get_by_role("heading", name="Oversigt")).to_be_visible()
    page.wait_for_function("window.htmx !== undefined")
    page.wait_for_function(
        "location.pathname === '/' && location.search.includes('publication=')"
    )
