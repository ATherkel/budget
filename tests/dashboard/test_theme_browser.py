# Copyright 2026 Therkel
"""The dashboard's light and dark colour schemes, seen in a real browser."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

import pytest
from playwright.sync_api import Browser, Page

from tests.dashboard.colour import relative_luminance
from tests.dashboard.live import BrowserDashboard

type Scheme = Literal["light", "dark"]
type Shade = Literal["light", "dark", "neither"]

RGB = re.compile(r"rgba?\((\d+), (\d+), (\d+)")


def shade(css_colour: str) -> Shade:
    """Name a computed `rgb()` colour near either end of the luminance scale."""
    match = RGB.match(css_colour)
    assert match, f"not a computed rgb() colour: {css_colour}"
    red, green, blue = (int(channel) for channel in match.groups())
    luminance = relative_luminance(red, green, blue)
    if luminance < 0.1:
        return "dark"
    if luminance > 0.5:
        return "light"
    return "neither"


def page_shades(page: Page) -> tuple[Shade, Shade]:
    """Shades of the page background and of its body text."""
    background, text = page.evaluate(
        "() => { const style = getComputedStyle(document.body);"
        " return [style.backgroundColor, style.color]; }"
    )
    return shade(background), shade(text)


def native_text_shade(page: Page) -> Shade:
    """Shade of the browser's own text colour for the scheme in use."""
    return shade(
        page.evaluate(
            "() => { const probe = document.createElement('span');"
            " probe.style.color = 'CanvasText'; document.body.append(probe);"
            " const colour = getComputedStyle(probe).color; probe.remove();"
            " return colour; }"
        )
    )


@contextmanager
def screen_set_to(browser: Browser, os_scheme: Scheme) -> Iterator[Page]:
    """A browser tab whose operating system prefers `os_scheme`."""
    context = browser.new_context(color_scheme=os_scheme)
    try:
        yield context.new_page()
    finally:
        context.close()


@pytest.mark.parametrize(
    ("os_scheme", "background", "text"),
    [("light", "light", "dark"), ("dark", "dark", "light")],
    ids=["light OS", "dark OS"],
)
def test_the_page_follows_the_operating_system_colour_scheme(
    browser: Browser,
    dashboard: BrowserDashboard,
    os_scheme: Scheme,
    background: Shade,
    text: Shade,
) -> None:
    with screen_set_to(browser, os_scheme) as screen:
        screen.goto(f"{dashboard.url}/login")

        # Native controls and scrollbars draw their text like the page's.
        assert (page_shades(screen), native_text_shade(screen)) == (
            (background, text),
            text,
        )


@pytest.mark.parametrize(
    ("os_scheme", "chosen", "background_and_text"),
    [("dark", "light", ("light", "dark")), ("light", "dark", ("dark", "light"))],
    ids=["dark OS, light chosen", "light OS, dark chosen"],
)
def test_a_chosen_scheme_on_the_page_overrides_the_operating_system(
    browser: Browser,
    dashboard: BrowserDashboard,
    os_scheme: Scheme,
    chosen: Scheme,
    background_and_text: tuple[Shade, Shade],
) -> None:
    with screen_set_to(browser, os_scheme) as screen:
        screen.goto(f"{dashboard.url}/login")

        screen.evaluate(
            "chosen => document.documentElement.dataset.theme = chosen", chosen
        )

        # Native controls and scrollbars follow the chosen scheme too.
        colour_scheme = screen.evaluate(
            "() => getComputedStyle(document.documentElement).colorScheme"
        )
        assert (page_shades(screen), colour_scheme) == (background_and_text, chosen)
