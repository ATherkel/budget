# Copyright 2026 Therkel
"""Colour literals live only in the dashboard's colour tokens."""

import re
from pathlib import Path

import budget.dashboard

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
