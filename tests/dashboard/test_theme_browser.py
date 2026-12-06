# Copyright 2026 Therkel
"""The dashboard's light and dark colour schemes, seen in a real browser."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from tests.dashboard.colour import relative_luminance
from tests.dashboard.live import BrowserDashboard, log_in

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


def dark_mode_toggle(page: Page) -> Locator:
    """The page header's switch between the light and the dark scheme."""
    return page.get_by_role("banner").get_by_role(
        "button", name="Mørkt tema", exact=True
    )


@pytest.mark.parametrize(
    ("os_scheme", "pressed"),
    [("light", "false"), ("dark", "true")],
    ids=["light OS", "dark OS"],
)
def test_every_page_header_offers_a_dark_mode_toggle_showing_its_state(
    browser: Browser,
    dashboard: BrowserDashboard,
    os_scheme: Scheme,
    pressed: str,
) -> None:
    with screen_set_to(browser, os_scheme) as screen:
        screen.goto(f"{dashboard.url}/login")
        expect(dark_mode_toggle(screen)).to_have_attribute("aria-pressed", pressed)

        log_in(screen, dashboard)
        expect(dark_mode_toggle(screen)).to_have_attribute("aria-pressed", pressed)


def press_by_keyboard(toggle: Locator) -> None:
    """Activate `toggle` as a keyboard reader does: focus it, press Space."""
    toggle.focus()
    toggle.page.keyboard.press("Space")


@pytest.mark.parametrize(
    ("os_scheme", "after_each_press"),
    [
        ("light", [("dark", "true"), ("light", "false")]),
        ("dark", [("light", "false"), ("dark", "true")]),
    ],
    ids=["light OS", "dark OS"],
)
def test_pressing_the_toggle_switches_to_the_other_scheme_and_back(
    browser: Browser,
    dashboard: BrowserDashboard,
    os_scheme: Scheme,
    after_each_press: list[tuple[Shade, str]],
) -> None:
    with screen_set_to(browser, os_scheme) as screen:
        screen.goto(f"{dashboard.url}/login")
        toggle = dark_mode_toggle(screen)
        shown = []

        for _ in after_each_press:
            press_by_keyboard(toggle)
            shown.append((page_shades(screen)[0], toggle.get_attribute("aria-pressed")))

        # Each entry: the background's shade, and whether the toggle is pressed.
        assert shown == after_each_press


@pytest.mark.parametrize(
    ("os_scheme", "chosen", "kept"),
    [("light", "dark", ("dark", "true")), ("dark", "light", ("light", "false"))],
    ids=["light OS, dark chosen", "dark OS, light chosen"],
)
def test_the_chosen_scheme_is_kept_across_reload_and_pages(
    browser: Browser,
    dashboard: BrowserDashboard,
    os_scheme: Scheme,
    chosen: Scheme,
    kept: tuple[Shade, str],
) -> None:
    with screen_set_to(browser, os_scheme) as screen:
        screen.goto(f"{dashboard.url}/login")
        toggle = dark_mode_toggle(screen)
        press_by_keyboard(toggle)
        shown = []

        screen.reload()
        shown.append((page_shades(screen)[0], toggle.get_attribute("aria-pressed")))
        log_in(screen, dashboard)
        shown.append((page_shades(screen)[0], toggle.get_attribute("aria-pressed")))
        # The choice belongs to the browser, so a new tab shows it too.
        new_tab = screen.context.new_page()
        new_tab.goto(f"{dashboard.url}/login")
        new_toggle = dark_mode_toggle(new_tab)
        shown.append(
            (page_shades(new_tab)[0], new_toggle.get_attribute("aria-pressed"))
        )
        # It names a scheme: it holds when the system later moves to it.
        new_tab.emulate_media(color_scheme=chosen)
        new_tab.reload()
        shown.append(
            (page_shades(new_tab)[0], new_toggle.get_attribute("aria-pressed"))
        )

        # Each entry: the background's shade, and whether the toggle is pressed.
        assert shown == [kept, kept, kept, kept]


# Runs before any page script: notes whether the page body existed yet each
# time the chosen scheme was set on <html>.
WATCH_THEME_TIMING = """
window.themeSetWithBody = [];
new MutationObserver(() => {
  window.themeSetWithBody.push(document.body !== null);
}).observe(document, { attributeFilter: ["data-theme"], subtree: true });
"""


def test_a_kept_scheme_is_applied_before_the_page_is_drawn(
    browser: Browser,
    dashboard: BrowserDashboard,
) -> None:
    with screen_set_to(browser, "light") as screen:
        screen.goto(f"{dashboard.url}/login")
        press_by_keyboard(dark_mode_toggle(screen))
        screen.add_init_script(WATCH_THEME_TIMING)

        screen.reload()

        # Set while only <head> existed, so the light scheme never shows.
        assert screen.evaluate("window.themeSetWithBody") == [False]


def test_the_toggle_follows_a_live_change_of_system_scheme(
    browser: Browser,
    dashboard: BrowserDashboard,
) -> None:
    with screen_set_to(browser, "light") as screen:
        screen.goto(f"{dashboard.url}/login")
        toggle = dark_mode_toggle(screen)

        screen.emulate_media(color_scheme="dark")

        # Nothing chosen: the page follows the system, and so does the toggle.
        expect(toggle).to_have_attribute("aria-pressed", "true")
        assert page_shades(screen)[0] == "dark"
