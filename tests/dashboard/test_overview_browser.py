# Copyright 2026 Therkel
"""Real-browser dashboard behavior that HTTP response assertions cannot prove."""

import math
import os
import re
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
import uvicorn
from playwright.sync_api import Browser, Locator, Page, Route, expect, sync_playwright

from budget.dashboard import create_app
from budget.gold import GoldResult, MonthlyBalanceSnapshot, ReportingMonth
from budget.gold.store import GoldStore
from budget.profiles import Profile
from tests.dashboard.households import HOUSEHOLD_PHRASE, dashboard_profile
from tests.gold.publishing import CONFIGURATION, RECIPE
from tests.gold.worked_example import CURRENT, PUBLICATION, RECORDS

NOW = datetime(2026, 5, 31, 22, 30, tzinfo=UTC)


@dataclass(frozen=True)
class BrowserDashboard:
    """A live dashboard and the synthetic profile behind it."""

    url: str
    profile: Profile


@pytest.fixture
def dashboard(tmp_path: Path) -> Iterator[BrowserDashboard]:
    profile = dashboard_profile(tmp_path)
    with GoldStore(profile) as store:
        for publication_id in (1, 2):
            published = replace(PUBLICATION, publication_id=publication_id)
            store.publish(GoldResult(published, RECORDS), RECIPE, CONFIGURATION)
    yield from _serve(profile, NOW)


@pytest.fixture
def long_history(tmp_path: Path) -> Iterator[BrowserDashboard]:
    """Serve 22 selectable months: snapshots from 2025-01, a clock in 2026-10."""
    yield from _history_from(
        tmp_path, ReportingMonth(2025, 1), datetime(2026, 10, 20, 12, tzinfo=UTC)
    )


@pytest.fixture
def no_january(tmp_path: Path) -> Iterator[BrowserDashboard]:
    """Serve 2025-03 through 2025-10: selectable months with no January."""
    yield from _history_from(
        tmp_path, ReportingMonth(2025, 3), datetime(2025, 10, 20, 12, tzinfo=UTC)
    )


def _history_from(
    tmp_path: Path, first_month: ReportingMonth, now: datetime
) -> Iterator[BrowserDashboard]:
    """Serve the worked example with an extra snapshot at `first_month`."""
    profile = dashboard_profile(tmp_path)
    first = MonthlyBalanceSnapshot(
        account_id=CURRENT,
        month=first_month,
        opening_balance=None,
        closing_balance=None,
        coverage="no_data",
        late_bookings_settled=True,
    )
    records = replace(RECORDS, monthly_balances=(first, *RECORDS.monthly_balances))
    with GoldStore(profile) as store:
        store.publish(GoldResult(PUBLICATION, records), RECIPE, CONFIGURATION)
    yield from _serve(profile, now)


def _serve(profile: Profile, now: datetime) -> Iterator[BrowserDashboard]:
    """Serve the dashboard of `profile` with its clock at `now`."""
    socket_number = socket.socket()
    socket_number.bind(("127.0.0.1", 0))
    port = int(socket_number.getsockname()[1])
    socket_number.close()
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(profile, clock=lambda: now),
            host="127.0.0.1",
            port=port,
            log_level="error",
            # A connection a closed browser context left open must not hold
            # the shutdown past the join below.
            timeout_graceful_shutdown=5,
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    if not server.started:
        pytest.fail("the synthetic dashboard server did not start")
    try:
        yield BrowserDashboard(f"http://127.0.0.1:{port}", profile)
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        if thread.is_alive():
            pytest.fail("the synthetic dashboard server did not stop")


@pytest.fixture(scope="session")
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        chrome = playwright.chromium.launch(channel="chrome", headless=True)
        try:
            yield chrome
        finally:
            chrome.close()


@pytest.fixture
def page(browser: Browser) -> Iterator[Page]:
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    screen = context.new_page()
    try:
        yield screen
    finally:
        context.close()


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


def choose_months(page: Page, first: str, last: str) -> None:
    """Pick a range with "Fra" and "Til", then wait for the address to name it."""
    assert (
        page.get_by_label("Fra", exact=True).count(),
        page.get_by_label("Til", exact=True).count(),
    ) == (1, 1), "the form offers no 'Fra' and 'Til' month pickers"
    # With scripts the timeline hides the selects; choosing them directly
    # still sends the change the timeline would.
    page.get_by_label("Fra", exact=True).select_option(first, force=True)
    page.get_by_label("Til", exact=True).select_option(last, force=True)
    page.wait_for_function(
        f"location.search.includes('first_month={first}&last_month={last}')"
    )


def expect_months(page: Page, first: str, last: str) -> None:
    """Expect "Fra" and "Til" to show the range from `first` to `last`."""
    expect(page.get_by_label("Fra", exact=True)).to_have_value(first)
    expect(page.get_by_label("Til", exact=True)).to_have_value(last)


def test_back_after_a_new_publication_restores_the_initially_opened_build(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)
    expect(page.locator('input[name="publication"]')).to_have_value("2")

    savings = page.get_by_role("checkbox", name="Joint savings")
    savings.uncheck()
    page.wait_for_function(
        "location.search.includes('publication=2')"
        " && location.search.includes('account=joint-current')"
        " && !location.search.includes('account=joint-savings')"
    )
    with GoldStore(dashboard.profile) as store:
        published = replace(PUBLICATION, publication_id=3)
        store.publish(GoldResult(published, RECORDS), RECIPE, CONFIGURATION)

    page.go_back()
    expect(page.locator('input[name="publication"]')).to_have_value("2")


def _choose_view(page: Page, mode: str, tab: str) -> None:
    if mode == "advanced":
        advanced = page.get_by_role("radio", name="Avanceret")
        advanced.focus()
        page.keyboard.press("Space")
        if tab == "details":
            page.get_by_role("link", name="Detaljer").click()
    expect(page.locator("#report")).to_have_attribute("data-mode", mode)
    expect(page.locator("#report")).to_have_attribute("data-tab", tab)


@pytest.mark.parametrize(
    ("mode", "tab"),
    [
        ("simple", "overview"),
        ("advanced", "details"),
    ],
)
def test_empty_selection_survives_reload_back_and_forward(
    page: Page,
    dashboard: BrowserDashboard,
    mode: str,
    tab: str,
) -> None:
    log_in(page, dashboard)
    _choose_view(page, mode, tab)
    current = page.get_by_role("checkbox", name="Joint current")
    savings = page.get_by_role("checkbox", name="Joint savings")
    current.uncheck()
    savings.uncheck()
    page.wait_for_function("!location.search.includes('account=')")
    expect(page.locator("#report-region")).to_contain_text("Vælg mindst én konto.")

    page.reload()
    expect(current).not_to_be_checked()
    expect(savings).not_to_be_checked()
    expect(page.locator("#report-region")).to_contain_text("Vælg mindst én konto.")
    expect(page).to_have_url(
        re.compile(
            r"/\?publication=2&reference_date=2026-06-01&first_month=2026-06&last_month=2026-06"
            rf"&mode={mode}&tab={tab}&comparison=amounts$"
        )
    )

    current.check()
    page.wait_for_function("location.search.includes('account=joint-current')")
    expect(current).to_be_checked()

    page.go_back()
    expect(current).not_to_be_checked()
    expect(page.locator("#report-region")).to_contain_text("Vælg mindst én konto.")
    expect(page).to_have_url(
        re.compile(
            r"/\?publication=2&reference_date=2026-06-01&first_month=2026-06&last_month=2026-06"
            rf"&mode={mode}&tab={tab}&comparison=amounts$"
        )
    )

    page.go_forward()
    expect(current).to_be_checked()
    expect(savings).not_to_be_checked()


def test_only_ticks_only_its_account_and_updates_the_report_in_place(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)
    # Start with savings unticked, so "kun" has to tick it as well.
    page.get_by_label("Joint savings", exact=True).uncheck()
    page.wait_for_function("!location.search.includes('account=joint-savings')")
    # A full page load would forget this mark.
    page.evaluate("window.stillThisPage = true")

    page.locator("#only-joint-savings").click()

    expect(page.locator("#report")).to_have_attribute("data-accounts", "joint-savings")
    expect(page.get_by_label("Joint current", exact=True)).not_to_be_checked()
    expect(page.get_by_label("Joint savings", exact=True)).to_be_checked()
    expect(page).to_have_url(
        re.compile(
            r"/\?publication=2&reference_date=2026-06-01"
            r"&account=joint-savings&first_month=2026-06&last_month=2026-06"
            r"&mode=simple&tab=overview&comparison=amounts$"
        )
    )
    assert page.evaluate("window.stillThisPage === true"), "the page was reloaded"


def test_none_and_all_change_every_box_in_place_and_move_the_address(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)
    # A full page load would forget this mark.
    page.evaluate("window.stillThisPage = true")

    page.locator("#accounts-none").click()
    expect(page.locator("#report-region")).to_contain_text("Vælg mindst én konto.")
    expect(page.get_by_label("Joint current", exact=True)).not_to_be_checked()
    expect(page.get_by_label("Joint savings", exact=True)).not_to_be_checked()
    expect(page).to_have_url(
        re.compile(
            r"/\?publication=2&reference_date=2026-06-01&first_month=2026-06&last_month=2026-06"
            r"&mode=simple&tab=overview&comparison=amounts$"
        )
    )

    page.locator("#accounts-all").click()
    expect(page.locator("#report")).to_have_attribute(
        "data-accounts", "joint-current joint-savings"
    )
    expect(page.get_by_label("Joint current", exact=True)).to_be_checked()
    expect(page.get_by_label("Joint savings", exact=True)).to_be_checked()
    expect(page).to_have_url(
        re.compile(
            r"/\?publication=2&reference_date=2026-06-01"
            r"&account=joint-current&account=joint-savings&first_month=2026-06&last_month=2026-06"
            r"&mode=simple&tab=overview&comparison=amounts$"
        )
    )
    assert page.evaluate("window.stillThisPage === true"), "the page was reloaded"


def test_a_shortcut_opened_in_a_new_tab_leaves_this_page_as_it_was(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)

    with page.context.expect_page(timeout=5000) as opened:
        page.locator("#only-joint-savings").click(modifiers=["Control"])

    expect(opened.value).to_have_url(re.compile(r"&account=joint-savings&first_month="))
    expect(page.get_by_label("Joint current", exact=True)).to_be_checked()
    expect(page.get_by_label("Joint savings", exact=True)).to_be_checked()


def test_a_shortcut_names_the_months_shown_after_the_months_change(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)

    choose_months(page, "2026-03", "2026-04")

    for shortcut in ("#only-joint-savings", "#accounts-all", "#accounts-none"):
        expect(page.locator(shortcut)).to_have_attribute(
            "href", re.compile(r"&first_month=2026-03&last_month=2026-04&")
        )


def test_a_shortcut_keeps_the_mode_chosen_on_the_page(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)

    page.get_by_label("Avanceret", exact=True).check()
    page.wait_for_function("location.search.includes('mode=advanced')")

    for shortcut in ("#only-joint-savings", "#accounts-all", "#accounts-none"):
        expect(page.locator(shortcut)).to_have_attribute(
            "href", re.compile(r"&mode=advanced&")
        )


def test_active_request_failure_is_visible_accessible_and_retryable(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)
    page.route("**/report?*", lambda route: route.abort("failed"))

    page.get_by_label("Joint savings", exact=True).uncheck()

    alert = page.get_by_role("alert")
    expect(alert).to_be_visible()
    expect(alert).to_contain_text("Rapporten kunne ikke hentes.")
    expect(alert).to_contain_text("De viste tal er ikke opdateret.")
    expect(page.get_by_role("button", name="Prøv igen")).to_be_visible()

    page.unroute("**/report?*")
    page.get_by_role("button", name="Prøv igen").click()
    expect(page.get_by_role("alert")).to_have_count(0)
    expect(page.locator("#report-region #report")).to_have_count(1)


@pytest.mark.parametrize(
    ("mode", "tab"),
    [
        ("simple", "overview"),
        ("advanced", "overview"),
        ("advanced", "details"),
    ],
)
def test_a_superseded_failure_cannot_replace_a_newer_successful_report(
    page: Page,
    dashboard: BrowserDashboard,
    mode: str,
    tab: str,
) -> None:
    log_in(page, dashboard)
    _choose_view(page, mode, tab)
    pending = []
    old_request_handled = False

    def hold_old_report(route: Route) -> None:
        url = route.request.url
        if "month=2026-06" in url:
            pending.append(route)
        else:
            route.continue_()

    page.route("**/report?*", hold_old_report)
    page.evaluate(
        """() => {
          for (const id of ['race-old', 'race-new']) {
            const source = document.createElement('button');
            source.id = id;
            source.type = 'button';
            document.body.append(source);
          }
        }"""
    )
    try:
        old_url = (
            "/report?publication=2&reference_date=2026-06-01"
            f"&account=joint-current&first_month=2026-06&last_month=2026-06&mode={mode}&tab={tab}"
        )
        page.evaluate(
            """(url) => {
              htmx.ajax(
                'GET',
                url,
                {
                  source: document.querySelector('#race-old'),
                  target: '#report-region',
                  swap: 'innerHTML'
                }
              );
            }""",
            old_url,
        )
        page.wait_for_timeout(100)
        assert len(pending) == 1, "the first report request was not held"

        new_url = (
            "/report?publication=2&reference_date=2026-06-01"
            f"&account=joint-current&first_month=2026-05&last_month=2026-05&mode={mode}&tab={tab}"
        )
        page.evaluate(
            """(url) => {
              htmx.ajax(
                'GET',
                url,
                {
                  source: document.querySelector('#race-new'),
                  target: '#report-region',
                  swap: 'innerHTML'
                }
              );
            }""",
            new_url,
        )
        page.wait_for_function("location.search.includes('month=2026-05')")
        expect(page.locator("#report")).to_have_attribute("data-month", "2026-05")

        pending[0].abort("failed")
        old_request_handled = True
        page.wait_for_timeout(250)

        expect(page.get_by_role("alert")).to_have_count(0)
        expect(page.locator("#report")).to_have_attribute("data-month", "2026-05")
        expect(page.locator("#report")).to_have_attribute("data-mode", mode)
        expect(page.locator("#report")).to_have_attribute("data-tab", tab)
        expect(page.locator('input[name="tab"]')).to_have_value(tab)
        expect(page).to_have_url(
            re.compile(rf".*month=2026-05&mode={mode}&tab={tab}&comparison=amounts")
        )
    finally:
        if pending and not old_request_handled:
            pending[0].abort("failed")
        page.unroute("**/report?*")


def test_login_and_account_selection_work_from_the_keyboard(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    page.goto(f"{dashboard.url}/login")
    passphrase = page.get_by_label("Adgangskode")
    expect(passphrase).to_be_focused()
    page.keyboard.type(HOUSEHOLD_PHRASE)
    page.keyboard.press("Tab")
    expect(page.get_by_role("button", name="Log ind")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Oversigt")).to_be_visible()

    current = page.get_by_label("Joint current", exact=True)
    current.focus()
    page.keyboard.press("Space")
    expect(current).not_to_be_checked()
    page.wait_for_function(
        "location.search.includes('account=joint-savings')"
        " && !location.search.includes('account=joint-current')"
    )

    # Each account's "kun" link follows its box in the tab order.
    page.keyboard.press("Tab")
    expect(page.locator("#only-joint-current")).to_be_focused()
    page.keyboard.press("Tab")
    savings = page.get_by_label("Joint savings", exact=True)
    expect(savings).to_be_focused()
    page.keyboard.press("Space")
    expect(savings).not_to_be_checked()
    expect(page.get_by_role("heading", name="Ingen konti valgt")).to_be_visible()


def test_shared_shell_is_usable_at_desktop_and_phone_widths(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)
    footer = page.locator(".site-footer")
    expect(footer).to_contain_text("Beskyttet adgang")
    expect(footer).not_to_contain_text("Kun på denne maskine")
    selection = page.locator(".selection-panel")
    report = page.locator(".report-panel")
    selection_box = selection.bounding_box()
    report_box = report.bounding_box()
    assert selection_box is not None
    assert report_box is not None
    assert selection_box["x"] < report_box["x"]
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

    screenshot_dir = os.environ.get("PR310_SCREENSHOT_DIR")
    destination = None if screenshot_dir is None else Path(screenshot_dir)
    if destination is not None:
        destination.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=destination / "dashboard-desktop.png", full_page=True)

    page.set_viewport_size({"width": 390, "height": 844})
    selection_box = selection.bounding_box()
    report_box = report.bounding_box()
    assert selection_box is not None
    assert report_box is not None
    assert selection_box["y"] < report_box["y"]
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    expect(page.get_by_role("heading", name="Oversigt")).to_be_visible()
    expect(page.get_by_role("button", name="Vis rapport")).to_be_visible()

    if destination is not None:
        page.screenshot(path=destination / "dashboard-phone.png", full_page=True)


def test_the_unclassified_bucket_stays_readable_at_phone_width(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)
    page.set_viewport_size({"width": 390, "height": 844})
    bucket = page.locator("#unclassified")
    expect(bucket).to_contain_text("Ukategoriseret")
    bucket_box = bucket.bounding_box()
    assert bucket_box is not None
    for value_id, label in (("unclassified-in", "Ind"), ("unclassified-out", "Ud")):
        value = page.locator(f"#{value_id}")
        expect(value).to_be_visible()
        # The direction is named in words next to the value, never by colour.
        expect(value.locator("xpath=..")).to_contain_text(label)
        box = value.bounding_box()
        assert box is not None
        assert bucket_box["x"] <= box["x"]
        assert box["x"] + box["width"] <= bucket_box["x"] + bucket_box["width"]
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_a_category_detail_opens_and_closes_by_keyboard_and_through_history(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)
    choose_months(page, "2026-04", "2026-04")

    rent = page.get_by_role("link", name="Rent")
    rent.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Rent, april 2026")).to_be_visible()

    page.go_back()
    expect(page.get_by_role("heading", name="Oversigt")).to_be_visible()
    expect_months(page, "2026-04", "2026-04")
    expect(page.get_by_role("link", name="Rent")).to_be_visible()

    page.go_forward()
    expect(page.get_by_role("heading", name="Rent, april 2026")).to_be_visible()
    back = page.get_by_role("link", name="Tilbage til oversigten")
    back.focus()
    page.keyboard.press("Enter")
    expect_months(page, "2026-04", "2026-04")


def test_a_category_detail_is_readable_at_phone_width(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(
        f"{dashboard.url}/category?publication=2&reference_date=2026-05-31"
        "&account=joint-current&account=joint-savings&first_month=2026-01&last_month=2026-04"
        "&group=housing"
    )

    expect(
        page.get_by_role("heading", name="Housing, januar\N{EN DASH}april 2026")
    ).to_be_visible()
    expect(page.locator("#detail-rows")).to_contain_text("Utilities")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_advanced_mode_is_keyboard_accessible_and_survives_history(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)
    choose_months(page, "2026-04", "2026-04")

    advanced = page.get_by_role("radio", name="Avanceret")
    advanced.focus()
    page.keyboard.press("Space")
    expect(advanced).to_be_checked()
    expect(page.locator("#report")).to_have_attribute("data-mode", "advanced")
    expect(page.locator("#report")).to_have_attribute("data-tab", "overview")
    expect(page.get_by_role("link", name="Detaljer")).to_have_count(1)
    expect(page.get_by_role("link", name="Kontrol")).to_have_count(1)
    expect(page).to_have_url(
        re.compile(r".*month=2026-04&mode=advanced&tab=overview.*")
    )
    page.set_viewport_size({"width": 390, "height": 844})
    expect(page.get_by_role("group", name="Visning")).to_be_visible()
    expect(_timeline(page)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

    rent = page.get_by_role("link", name="Rent")
    rent.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Rent, april 2026")).to_be_visible()
    expect(page).to_have_url(re.compile(r".*mode=advanced&tab=overview.*"))

    page.go_back()
    expect_months(page, "2026-04", "2026-04")
    expect(page.get_by_role("radio", name="Avanceret")).to_be_checked()
    expect(page.locator("#report")).to_have_attribute("data-mode", "advanced")
    assert "25.000" not in str(page.evaluate("history.state"))

    page.go_forward()
    expect(page.get_by_role("heading", name="Rent, april 2026")).to_be_visible()
    back = page.get_by_role("link", name="Tilbage til oversigten")
    back.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("radio", name="Avanceret")).to_be_checked()
    expect(page.locator("#report")).to_have_attribute("data-mode", "advanced")


def _open_details_at_month(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)
    choose_months(page, "2026-03", "2026-03")

    advanced = page.get_by_role("radio", name="Avanceret")
    advanced.focus()
    page.keyboard.press("Space")
    expect(page.locator("#report")).to_have_attribute("data-tab", "overview")

    details = page.get_by_role("link", name="Detaljer")
    expect(details).to_be_visible()
    details.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#report")).to_have_attribute("data-tab", "details")
    expect(page.get_by_role("heading", name="Kontodetaljer")).to_be_visible()
    expect(page).to_have_url(re.compile(r".*mode=advanced&tab=details.*"))


def _explanation_returns_to_current_account_details(
    page: Page,
    current: Locator,
    savings: Locator,
) -> None:
    explanation = page.get_by_role("link", name="Hvorfor tallene er ufuldstændige")
    explanation.focus()
    page.keyboard.press("Enter")
    back = page.get_by_role("link", name="Tilbage til oversigten")
    expect(back).to_be_visible()
    back.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#report")).to_have_attribute("data-tab", "details")
    expect(current).to_be_checked()
    expect(savings).not_to_be_checked()


def test_details_tab_keeps_selection_through_history_and_resets_after_mode_switch(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    _open_details_at_month(page, dashboard)

    choose_months(page, "2026-04", "2026-04")
    expect(page.locator("#report")).to_have_attribute("data-tab", "details")
    choose_months(page, "2026-03", "2026-03")
    expect(page.locator("#report")).to_have_attribute("data-tab", "details")

    advanced = page.get_by_role("radio", name="Avanceret")
    current = page.get_by_role("checkbox", name="Joint current")
    savings = page.get_by_role("checkbox", name="Joint savings")
    savings.uncheck()
    page.wait_for_function(
        "location.search.includes('account=joint-current')"
        " && !location.search.includes('account=joint-savings')"
        " && location.search.includes('tab=details')"
    )
    expect(page.locator("#report")).to_have_attribute("data-tab", "details")

    page.go_back()
    expect(savings).to_be_checked()
    expect(page.locator("#report")).to_have_attribute("data-tab", "details")
    page.go_forward()
    expect(savings).not_to_be_checked()
    expect(page.locator("#report")).to_have_attribute("data-tab", "details")

    _explanation_returns_to_current_account_details(page, current, savings)

    current.uncheck()
    page.wait_for_function("!location.search.includes('account=')")
    expect(page.locator("#report-region")).to_contain_text("Vælg mindst én konto.")
    expect(page.locator('input[name="tab"]')).to_have_value("details")

    simple = page.get_by_role("radio", name="Enkel")
    simple.focus()
    page.keyboard.press("Space")
    expect(page).to_have_url(re.compile(r".*mode=simple&tab=overview.*"))
    expect(page.locator('input[name="tab"]')).to_have_value("overview")

    advanced.focus()
    page.keyboard.press("Space")
    expect(page).to_have_url(re.compile(r".*mode=advanced&tab=overview.*"))
    expect(page.locator('input[name="tab"]')).to_have_value("overview")

    current.check()
    page.wait_for_function("location.search.includes('account=joint-current')")
    expect(page.locator("#report")).to_have_attribute("data-tab", "overview")
    expect(page.locator('input[name="active_mode"]')).to_have_value("advanced")
    expect(page.locator('input[name="tab"]')).to_have_value("overview")

    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role("link", name="Detaljer").click()
    expect(page.get_by_role("heading", name="Kontodetaljer")).to_be_visible()
    expect(page.get_by_role("link", name="Detaljer")).to_have_attribute(
        "aria-current", "page"
    )
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_empty_switches_and_basic_explanation_restore_the_pinned_advanced_view(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)
    choose_months(page, "2026-03", "2026-03")
    advanced = page.get_by_role("radio", name="Avanceret")
    advanced.focus()
    page.keyboard.press("Space")
    expect(advanced).to_be_checked()

    explanation = page.get_by_role("link", name="Hvorfor tallene er ufuldstændige")
    explanation.focus()
    page.keyboard.press("Enter")
    expect(
        page.get_by_role("heading", name="Om tallene for marts 2026")
    ).to_be_visible()
    page.go_back()
    expect(advanced).to_be_checked()
    expect_months(page, "2026-03", "2026-03")

    page.get_by_label("Joint current", exact=True).uncheck()
    page.get_by_label("Joint savings", exact=True).uncheck()
    page.wait_for_function("!location.search.includes('account=')")
    expect(page.locator("#report-region")).to_contain_text("Vælg mindst én konto.")

    simple = page.get_by_role("radio", name="Enkel")
    simple.focus()
    page.keyboard.press("Space")
    expect(simple).to_be_checked()
    expect(page).to_have_url(re.compile(r".*month=2026-03&mode=simple&tab=overview.*"))

    advanced.focus()
    page.keyboard.press("Space")
    expect(advanced).to_be_checked()
    expect(page).to_have_url(
        re.compile(r".*month=2026-03&mode=advanced&tab=overview.*")
    )

    page.get_by_label("Joint current", exact=True).check()
    page.wait_for_function("location.search.includes('account=joint-current')")
    expect(page.get_by_role("radio", name="Avanceret")).to_be_checked()
    expect(page.locator("#report")).to_have_attribute("data-mode", "advanced")
    expect(page.locator("#report")).to_have_attribute("data-tab", "overview")


def test_kontrol_and_its_waterfall_are_readable_at_phone_width(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(
        f"{dashboard.url}/?publication=2&reference_date=2026-05-31"
        "&account=joint-current&account=joint-savings&first_month=2026-03&last_month=2026-03"
        "&mode=advanced&tab=checks"
    )
    page.get_by_text("Beregning for Joint current").click()

    expect(page.locator("#checks-verdict-joint-current")).to_have_text("Data mangler")
    expect(page.locator("#checks-waterfall-joint-current")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_a_summary_card_opens_by_click_and_by_keyboard_and_fits_a_phone(
    page: Page,
    dashboard: BrowserDashboard,
) -> None:
    log_in(page, dashboard)
    choose_months(page, "2026-04", "2026-04")
    card = page.locator("#income-card")
    head = card.locator("summary")
    expect(card).not_to_have_attribute("open", "")

    head.click()
    expect(card).to_have_attribute("open", "")
    head.click()
    expect(card).not_to_have_attribute("open", "")
    head.focus()
    page.keyboard.press("Enter")
    expect(card).to_have_attribute("open", "")
    expect(card).to_contain_text("SALARY")

    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def _timeline(page: Page) -> Locator:
    """Return the timeline that replaces "Fra" and "Til" when scripts run."""
    return page.get_by_role("group", name="Periode")


def test_every_selectable_month_lies_on_one_line_that_fits_a_phone(
    page: Page,
    long_history: BrowserDashboard,
) -> None:
    # #720 acceptance: 2025-01 through 2026-10 is 22 months on one line at
    # 360px, no horizontal scrolling, with year labels marking January.
    page.set_viewport_size({"width": 360, "height": 800})
    log_in(page, long_history)
    months = _timeline(page).get_by_role("button")
    expect(months).to_have_count(22)

    boxes = [m.bounding_box() or {"x": -1, "y": -1, "width": 0} for m in months.all()]
    tops = {round(box["y"]) for box in boxes}
    # Inside the viewport, so a timeline that scrolls or clips its own
    # months fails even though the page itself does not scroll.
    inside = all(box["x"] >= 0 and box["x"] + box["width"] <= 360 for box in boxes)
    januaries = [
        _timeline(page).get_by_role("button", name=f"januar {year}", exact=True)
        for year in (2025, 2026)
    ]
    labels = [
        _timeline(page).get_by_text(str(year), exact=True) for year in (2025, 2026)
    ]
    starts = [
        (
            round((m.bounding_box() or {"x": -99})["x"]),
            round((t.bounding_box() or {"x": 99})["x"]),
        )
        for m, t in zip(januaries, labels, strict=True)
    ]
    assert (
        len(tops),
        inside,
        page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"),
        [abs(month - label) <= 2 for month, label in starts],
        # The selects stay in the form, hidden: the timeline writes them.
        page.locator("#first_month, #last_month").count(),
        page.get_by_label("Fra", exact=True).is_visible(),
    ) == (1, True, True, [True, True], 2, False), (
        "the months are not one line of 22 under year labels in place of Fra/Til"
    )


def test_one_tap_selects_that_month_alone(
    page: Page,
    long_history: BrowserDashboard,
) -> None:
    # #720 acceptance: one tap on 2026-08 selects 2026-08 alone and the
    # overview reports August. The page opens on 2026-10.
    log_in(page, long_history)

    _timeline(page).get_by_role("button", name="august 2026", exact=True).click()

    expect_months(page, "2026-08", "2026-08")
    expect(page).to_have_url(re.compile(r"first_month=2026-08&last_month=2026-08"))
    expect(page.locator("#report-ready-title")).to_have_text("august 2026")
    expect(_timeline(page).locator("[aria-pressed=true]")).to_have_accessible_name(
        "august 2026"
    )


def test_a_second_tap_stretches_the_range_and_the_next_starts_over(
    page: Page,
    long_history: BrowserDashboard,
) -> None:
    # #720 acceptance: tapping 2026-04 then 2026-10 selects April through
    # October; the next tap starts over. A second tap before the first
    # stretches backwards, and Enter taps as a click does.
    log_in(page, long_history)

    def tap(name: str) -> None:
        _timeline(page).get_by_role("button", name=name, exact=True).click()

    tap("april 2026")
    expect_months(page, "2026-04", "2026-04")
    _timeline(page).get_by_role("button", name="oktober 2026", exact=True).focus()
    page.keyboard.press("Enter")
    expect_months(page, "2026-04", "2026-10")
    expect(_timeline(page).locator("[aria-pressed=true]")).to_have_count(7)

    tap("juni 2026")
    expect_months(page, "2026-06", "2026-06")
    expect(_timeline(page).locator("[aria-pressed=true]")).to_have_count(1)
    tap("februar 2026")
    expect_months(page, "2026-02", "2026-06")
    expect(page.locator("#report-ready-title")).to_have_text(
        "februar\N{EN DASH}juni 2026"
    )


def _centre(locator: Locator) -> tuple[float, float]:
    box = locator.bounding_box()
    assert box is not None, "the month has no box on screen"
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


class _Finger:
    """Press, slide and release with a touch through Chromium's input events.

    Playwright's touchscreen only taps; a slide needs touchStart, touchMove
    and touchEnd, where the browser captures the pointer at the press.
    """

    def __init__(self, page: Page) -> None:
        self._session = page.context.new_cdp_session(page)

    def _send(self, kind: str, at: tuple[float, float] | None) -> None:
        points = [] if at is None else [{"x": at[0], "y": at[1]}]
        self._session.send(
            "Input.dispatchTouchEvent", {"type": kind, "touchPoints": points}
        )

    def down(self, at: tuple[float, float]) -> None:
        self._send("touchStart", at)

    def move(self, start: tuple[float, float], end: tuple[float, float]) -> None:
        for step in range(1, 6):
            self._send(
                "touchMove",
                (
                    start[0] + (end[0] - start[0]) * step / 5,
                    start[1] + (end[1] - start[1]) * step / 5,
                ),
            )

    def up(self) -> None:
        self._send("touchEnd", None)


class _Mouse:
    """Press, slide and release with the mouse, as `_Finger` does with a touch."""

    def __init__(self, page: Page) -> None:
        self._mouse = page.mouse

    def down(self, at: tuple[float, float]) -> None:
        self._mouse.move(*at)
        self._mouse.down()

    def move(self, start: tuple[float, float], end: tuple[float, float]) -> None:
        del start
        self._mouse.move(*end, steps=5)

    def up(self) -> None:
        self._mouse.up()


@pytest.mark.parametrize("pointer", ["mouse", "touch"])
def test_pressing_sliding_and_releasing_selects_from_press_to_release(
    browser: Browser,
    long_history: BrowserDashboard,
    pointer: str,
) -> None:
    # #720 acceptance: pressing 2026-10 and releasing on 2026-04 selects April
    # through October, with a label naming the month under the pointer while
    # sliding. A sweep leaves no first tap waiting: the next tap is a first.
    # A finger is captured by the month it pressed, so touch is tried too.
    context = browser.new_context(
        viewport={"width": 360, "height": 800}, has_touch=pointer == "touch"
    )
    page = context.new_page()
    try:
        log_in(page, long_history)

        def month(name: str) -> Locator:
            return _timeline(page).get_by_role("button", name=name, exact=True)

        october, june, april = (
            _centre(month(f"{name} 2026")) for name in ("oktober", "juni", "april")
        )
        hand = _Mouse(page) if pointer == "mouse" else _Finger(page)
        hand.down(october)
        hand.move(october, june)
        expect(_timeline(page).get_by_text("juni 2026", exact=True)).to_be_visible()
        hand.move(june, april)
        hand.up()
        expect_months(page, "2026-04", "2026-10")
        expect(_timeline(page).get_by_text("april 2026", exact=True)).to_be_hidden()
        expect(page.locator("#report-ready-title")).to_have_text(
            "april\N{EN DASH}oktober 2026"
        )

        month("august 2026").click()
        expect_months(page, "2026-08", "2026-08")
    finally:
        context.close()


@pytest.mark.parametrize("pointer", ["mouse", "touch"])
def test_dragging_either_handle_moves_that_end_of_the_range(
    browser: Browser,
    long_history: BrowserDashboard,
    pointer: str,
) -> None:
    # #720 acceptance: dragging either handle changes that end of the range.
    # April through October; the start handle goes to June, then the end
    # handle to August.
    context = browser.new_context(
        viewport={"width": 360, "height": 800}, has_touch=pointer == "touch"
    )
    page = context.new_page()
    try:
        log_in(page, long_history)

        def month(name: str) -> Locator:
            return _timeline(page).get_by_role("button", name=name, exact=True)

        month("april 2026").click()
        month("oktober 2026").click()
        expect_months(page, "2026-04", "2026-10")
        expect(_timeline(page).get_by_role("slider")).to_have_count(2)

        hand = _Mouse(page) if pointer == "mouse" else _Finger(page)
        for handle, target, expected in (
            ("Start på perioden", "juni 2026", ("2026-06", "2026-10")),
            ("Slut på perioden", "august 2026", ("2026-06", "2026-08")),
        ):
            start = _centre(_timeline(page).get_by_role("slider", name=handle))
            end = (_centre(month(target))[0], start[1])
            hand.down(start)
            hand.move(start, end)
            hand.up()
            expect_months(page, *expected)
        expect(page.locator("#report-ready-title")).to_have_text(
            "juni\N{EN DASH}august 2026"
        )
    finally:
        context.close()


def test_arrow_keys_on_a_handle_move_that_end_by_a_month(
    page: Page,
    long_history: BrowserDashboard,
) -> None:
    # A handle is a slider, so a keyboard moves it too, and it announces the
    # month it marks. April through October: the start handle steps right
    # twice, then the end handle steps left once.
    log_in(page, long_history)
    for name in ("april 2026", "oktober 2026"):
        _timeline(page).get_by_role("button", name=name, exact=True).click()
    expect_months(page, "2026-04", "2026-10")

    start = _timeline(page).get_by_role("slider", name="Start på perioden")
    end = _timeline(page).get_by_role("slider", name="Slut på perioden")
    start.focus()
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    expect_months(page, "2026-06", "2026-10")
    end.focus()
    page.keyboard.press("ArrowLeft")
    expect_months(page, "2026-06", "2026-09")
    assert (
        start.get_attribute("aria-valuetext"),
        end.get_attribute("aria-valuetext"),
    ) == ("juni 2026", "september 2026"), "a handle does not name its month"
    # In the Tab order: focus() alone would also reach tabindex -1.
    assert (start.get_attribute("tabindex"), end.get_attribute("tabindex")) == (
        "0",
        "0",
    ), "a handle cannot be reached with Tab"


def test_without_scripts_fra_and_til_choose_the_range(
    browser: Browser,
    long_history: BrowserDashboard,
) -> None:
    # #720 acceptance: without JavaScript the page still shows the "Fra" and
    # "Til" dropdowns. A reader picks with them and submits the form.
    context = browser.new_context(
        viewport={"width": 360, "height": 800}, java_script_enabled=False
    )
    page = context.new_page()
    try:
        page.goto(f"{long_history.url}/login")
        page.get_by_label("Adgangskode").fill(HOUSEHOLD_PHRASE)
        page.get_by_role("button", name="Log ind").click()
        expect(page.get_by_role("heading", name="Oversigt")).to_be_visible()

        expect(_timeline(page)).to_have_count(0)
        page.get_by_label("Fra", exact=True).select_option("2026-03")
        page.get_by_label("Til", exact=True).select_option("2026-05")
        page.get_by_role("button", name="Vis rapport").click()

        expect(page).to_have_url(re.compile(r"first_month=2026-03&last_month=2026-05"))
        expect(page.locator("#report-ready-title")).to_have_text(
            "marts\N{EN DASH}maj 2026"
        )
    finally:
        context.close()


def test_moving_and_clicking_elsewhere_after_a_tap_keeps_the_range(
    page: Page,
    long_history: BrowserDashboard,
) -> None:
    # A tap ends its press: the pointer moving over the months with no
    # button held, then a click elsewhere on the page, chooses nothing.
    log_in(page, long_history)
    april = _timeline(page).get_by_role("button", name="april 2026", exact=True)
    october = _timeline(page).get_by_role("button", name="oktober 2026", exact=True)

    april.click()
    expect_months(page, "2026-04", "2026-04")
    page.mouse.move(*_centre(october), steps=5)
    page.get_by_role("checkbox", name="Joint savings").uncheck()
    page.wait_for_function("!location.search.includes('account=joint-savings')")

    expect_months(page, "2026-04", "2026-04")
    expect(_timeline(page).get_by_text("oktober 2026", exact=True)).to_be_hidden()


def _luminance(css_colour: str) -> float:
    """Return the relative luminance of an `rgb(r, g, b)` colour (WCAG 2.2)."""
    channels = [int(part) / 255 for part in re.findall(r"\d+", css_colour)[:3]]
    linear = [
        c / 12.92 if c <= 0.04045 else math.pow((c + 0.055) / 1.055, 2.4)
        for c in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def test_the_chosen_months_stand_out_from_the_rest(
    page: Page,
    long_history: BrowserDashboard,
) -> None:
    # A sighted reader sees the range, not only a screen reader: a chosen
    # month's fill has at least 3:1 contrast with an unchosen one (WCAG 2.2
    # SC 1.4.11, non-text contrast). The page opens on 2026-10 alone.
    log_in(page, long_history)

    def fill(name: str) -> str:
        month = _timeline(page).get_by_role("button", name=name, exact=True)
        return str(month.evaluate("m => getComputedStyle(m).backgroundColor"))

    chosen, other = (_luminance(fill(name)) for name in ("oktober 2026", "maj 2026"))
    ratio = (max(chosen, other) + 0.05) / (min(chosen, other) + 0.05)
    assert ratio >= 3, f"the chosen month's fill contrasts only {ratio:.2f}:1"


def test_the_first_month_names_its_year_when_no_january_is_selectable(
    page: Page,
    no_january: BrowserDashboard,
) -> None:
    # Year labels mark January, and the first month too: a household whose
    # months start in March 2025 still sees which year the line shows.
    log_in(page, no_january)
    months = _timeline(page).get_by_role("button")
    expect(months).to_have_count(8)

    label = _timeline(page).get_by_text("2025", exact=True)
    expect(label).to_have_count(1)
    first_box, label_box = months.first.bounding_box(), label.bounding_box()
    assert first_box is not None
    assert label_box is not None
    assert abs(first_box["x"] - label_box["x"]) <= 2, "the year is not over March"


def test_month_boxes_are_tall_enough_to_press_and_clear_of_the_handles(
    page: Page,
    long_history: BrowserDashboard,
) -> None:
    # 22 months at 360px leave each box about 15px wide, so its height makes
    # up the press target: 44px, WCAG 2.2 SC 2.5.5 (Target Size, Enhanced).
    # The handles sit below the boxes, not over them.
    page.set_viewport_size({"width": 360, "height": 800})
    log_in(page, long_history)
    months = _timeline(page).get_by_role("button")
    expect(months).to_have_count(22)
    _timeline(page).get_by_role("button", name="april 2026", exact=True).click()
    _timeline(page).get_by_role("button", name="oktober 2026", exact=True).click()
    expect_months(page, "2026-04", "2026-10")

    boxes = [m.bounding_box() or {"y": 0, "height": 0} for m in months.all()]
    bottom = max(box["y"] + box["height"] for box in boxes)
    handles = _timeline(page).get_by_role("slider")
    tops = [(h.bounding_box() or {"y": 0})["y"] for h in handles.all()]
    assert (
        min(round(box["height"]) for box in boxes) >= 44,
        len(tops) == 2 and min(tops) >= bottom,
    ) == (True, True), "a month box is under 44px tall or a handle covers it"


def test_an_unchosen_month_box_shows_against_the_panel(
    page: Page,
    long_history: BrowserDashboard,
) -> None:
    # A box that is not chosen is still a control the reader must see: its
    # edge contrasts at least 3:1 with the panel behind it (WCAG 2.2 SC
    # 1.4.11, non-text contrast). The page opens on 2026-10 alone.
    log_in(page, long_history)
    unchosen = _timeline(page).get_by_role("button", name="maj 2026", exact=True)
    width, edge = unchosen.evaluate(
        "m => [parseFloat(getComputedStyle(m).borderTopWidth),"
        " getComputedStyle(m).borderTopColor]"
    )
    panel = str(
        page.locator(".selection-panel").evaluate(
            "p => getComputedStyle(p).backgroundColor"
        )
    )

    lighter, darker = sorted((_luminance(str(edge)), _luminance(panel)), reverse=True)
    ratio = (lighter + 0.05) / (darker + 0.05)
    assert (width >= 1, ratio >= 3) == (True, True), (
        f"an unchosen month's edge is {width}px at {ratio:.2f}:1 against the panel"
    )


def test_the_fra_and_til_labels_go_with_their_dropdowns(
    page: Page,
    long_history: BrowserDashboard,
) -> None:
    # With scripts the timeline replaces "Fra" and "Til": their labels hide
    # with their selects rather than sit around the timeline.
    log_in(page, long_history)
    expect(_timeline(page)).to_be_visible()

    for control in ("first_month", "last_month"):
        expect(page.locator(f'label[for="{control}"]')).to_be_hidden()
