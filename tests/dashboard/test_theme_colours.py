# Copyright 2026 Therkel
"""Colour literals live only in the dashboard's colour tokens."""

import re
from pathlib import Path

import budget.dashboard
from tests.dashboard.colour import contrast_ratio, hex_luminance

DASHBOARD = Path(budget.dashboard.__file__).parent
TOKENS = DASHBOARD / "static" / "base.css"

# CSS Color Module Level 4's named colours, as regex alternatives.
NAMED_COLOURS = (
    "aliceblue|antiquewhite|aqua|aquamarine|azure|beige|bisque|black|"
    "blanchedalmond|blue|blueviolet|brown|burlywood|cadetblue|chartreuse|"
    "chocolate|coral|cornflowerblue|cornsilk|crimson|cyan|darkblue|darkcyan|"
    "darkgoldenrod|darkgray|darkgreen|darkgrey|darkkhaki|darkmagenta|"
    "darkolivegreen|darkorange|darkorchid|darkred|darksalmon|darkseagreen|"
    "darkslateblue|darkslategray|darkslategrey|darkturquoise|darkviolet|"
    "deeppink|deepskyblue|dimgray|dimgrey|dodgerblue|firebrick|floralwhite|"
    "forestgreen|fuchsia|gainsboro|ghostwhite|gold|goldenrod|gray|green|"
    "greenyellow|grey|honeydew|hotpink|indianred|indigo|ivory|khaki|lavender|"
    "lavenderblush|lawngreen|lemonchiffon|lightblue|lightcoral|lightcyan|"
    "lightgoldenrodyellow|lightgray|lightgreen|lightgrey|lightpink|lightsalmon|"
    "lightseagreen|lightskyblue|lightslategray|lightslategrey|lightsteelblue|"
    "lightyellow|lime|limegreen|linen|magenta|maroon|mediumaquamarine|"
    "mediumblue|mediumorchid|mediumpurple|mediumseagreen|mediumslateblue|"
    "mediumspringgreen|mediumturquoise|mediumvioletred|midnightblue|mintcream|"
    "mistyrose|moccasin|navajowhite|navy|oldlace|olive|olivedrab|orange|"
    "orangered|orchid|palegoldenrod|palegreen|paleturquoise|palevioletred|"
    "papayawhip|peachpuff|peru|pink|plum|powderblue|purple|rebeccapurple|red|"
    "rosybrown|royalblue|saddlebrown|salmon|sandybrown|seagreen|seashell|"
    "sienna|silver|skyblue|slateblue|slategray|slategrey|snow|springgreen|"
    "steelblue|tan|teal|thistle|tomato|turquoise|violet|wheat|white|"
    "whitesmoke|yellow|yellowgreen"
)

COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
DECLARATION = re.compile(r"([\w-]+)\s*:\s*([^;{}]+);")
COLOUR_LITERAL = re.compile(
    r"#[0-9a-fA-F]{3,8}\b"
    r"|\b(?:rgb|rgba|hsl|hsla|hwb|lab|lch|oklab|oklch|color)\("
    rf"|(?<![\w-])(?:{NAMED_COLOURS})(?![\w(-])",
    re.IGNORECASE,
)
TEXT_COLOUR = re.compile(r"(?<![\w-])color\s*:\s*var\(--([\w-]+)\)")
BACKGROUND_COLOUR = re.compile(
    r"(?<![\w-])background(?:-color)?\s*:\s*var\(--([\w-]+)\)"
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


def tokens_used(pattern: re.Pattern[str]) -> set[str]:
    """Every token `pattern` finds in the dashboard's stylesheets, comments aside."""
    return {
        token
        for sheet in DASHBOARD.rglob("*.css")
        for token in pattern.findall(COMMENT.sub("", sheet.read_text(encoding="utf-8")))
    }


def test_every_text_colour_token_has_its_contrast_checked() -> None:
    assert tokens_used(TEXT_COLOUR) - TEXT_ON.keys() == set()


def test_every_background_token_has_its_contrast_checked() -> None:
    paired = {background for pairs in TEXT_ON.values() for background in pairs}

    assert tokens_used(BACKGROUND_COLOUR) - paired == set()


def test_contrast_matches_published_wcag_answers() -> None:
    # Black on white is the scale's maximum; #777777 on white is the
    # well-known grey that just misses AA at 4.48:1.
    assert (
        round(contrast_ratio(hex_luminance("#000000"), hex_luminance("#ffffff")), 2),
        round(contrast_ratio(hex_luminance("#777777"), hex_luminance("#ffffff")), 2),
    ) == (21.0, 4.48)
