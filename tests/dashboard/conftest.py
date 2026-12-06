# Copyright 2026 Therkel
"""Fixtures for the real-browser dashboard tests."""

import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
import uvicorn
from playwright.sync_api import Browser, Page, sync_playwright

from budget.dashboard import create_app
from budget.gold import GoldResult
from budget.gold.store import GoldStore
from tests.dashboard.households import dashboard_profile
from tests.dashboard.live import NOW, BrowserDashboard
from tests.gold.publishing import CONFIGURATION, RECIPE
from tests.gold.worked_example import PUBLICATION, RECORDS


@pytest.fixture
def dashboard(tmp_path: Path) -> Iterator[BrowserDashboard]:
    profile = dashboard_profile(tmp_path)
    with GoldStore(profile) as store:
        for publication_id in (1, 2):
            published = replace(PUBLICATION, publication_id=publication_id)
            store.publish(GoldResult(published, RECORDS), RECIPE, CONFIGURATION)

    socket_number = socket.socket()
    socket_number.bind(("127.0.0.1", 0))
    port = int(socket_number.getsockname()[1])
    socket_number.close()
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(profile, clock=lambda: NOW),
            host="127.0.0.1",
            port=port,
            log_level="error",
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
