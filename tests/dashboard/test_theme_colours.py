# Copyright 2026 Therkel
"""Colour literals live only in the dashboard's colour tokens."""

import re
from pathlib import Path

import budget.dashboard
from tests.dashboard.colour import contrast_ratio, hex_luminance

DASHBOARD = Path(budget.dashboard.__file__).parent
TOKENS = DASHBOARD / "static" / "base.css"

COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
DECLARATION = re.compile(r"([\w-]+)\s*:\s*([^;{}]+);")
COLOUR_LITERAL = re.compile(
    r"#[0-9a-fA-F]{3,8}\b"
    r"|\b(?:rgb|rgba|hsl|hsla|hwb|lab|lch|oklab|oklch|color)\("
    r"|(?<![\w-])(?:white|black)(?![\w-])",
    re.IGNORECASE,
)


def hard_coded_colours() -> list[str]:
    """Every declaration that writes a colour instead of naming a token."""
    found = []
    for sheet in sorted(DASHBOARD.rglob("*.css")):
        css = COMMENT.sub("", sheet.read_text(encoding="utf-8"))
        for prop, value in DECLARATION.findall(css):
            is_token = sheet == TOKENS and prop.startswith("--")
            if not is_token and COLOUR_LITERAL.search(value):
                where = sheet.relative_to(DASHBOARD).as_posix()
                found.append(f"{where}: {prop}: {value.strip()}")
    return found


def test_every_dashboard_colour_comes_from_a_colour_token() -> None:
    # A literal outside the tokens cannot follow the dark scheme.
    assert hard_coded_colours() == []


SCHEME_TOKEN = re.compile(
    r"--([\w-]+):\s*light-dark\((#[0-9a-f]{6}),\s*(#[0-9a-f]{6})\)"
)
BACKGROUNDS = (
    "canvas",
    "surface",
    "surface-muted",
    "field",
    "primary-tint",
    "danger-tint",
    "warning-tint",
)
# Text tokens and the backgrounds each one is drawn on.
TEXT_ON = {
    "ink": BACKGROUNDS,
    "ink-soft": BACKGROUNDS,
    "primary-strong": BACKGROUNDS,
    "danger": BACKGROUNDS,
    "accent": ("canvas", "surface"),
    "on-primary": ("primary", "primary-strong"),
    "canvas": ("ink",),
}
WCAG_AA_TEXT = 4.5


def test_text_meets_wcag_aa_contrast_in_both_schemes() -> None:
    css = TOKENS.read_text(encoding="utf-8")
    tokens = {name: (light, dark) for name, light, dark in SCHEME_TOKEN.findall(css)}

    too_faint = [
        f"{scheme}: {text} on {background} is {ratio:.2f}:1"
        for text, backgrounds in TEXT_ON.items()
        for background in backgrounds
        for scheme, side in (("light", 0), ("dark", 1))
        if (
            ratio := contrast_ratio(
                hex_luminance(tokens[text][side]),
                hex_luminance(tokens[background][side]),
            )
        )
        < WCAG_AA_TEXT
    ]

    assert too_faint == []
