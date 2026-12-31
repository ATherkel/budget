# Copyright 2026 Therkel
"""WCAG 2.2 colour arithmetic for the dashboard's colour tests."""

import math


def relative_luminance(red: int, green: int, blue: int) -> float:
    """WCAG 2.2 relative luminance of an sRGB colour with 0-255 channels."""

    def linear(channel: int) -> float:
        value = channel / 255
        if value <= 0.04045:
            return value / 12.92
        return math.pow((value + 0.055) / 1.055, 2.4)

    return 0.2126 * linear(red) + 0.7152 * linear(green) + 0.0722 * linear(blue)


def hex_luminance(colour: str) -> float:
    """Relative luminance of a `#rrggbb` colour."""
    digits = colour.removeprefix("#")
    red, green, blue = (int(digits[at : at + 2], 16) for at in (0, 2, 4))
    return relative_luminance(red, green, blue)


def contrast_ratio(first: float, second: float) -> float:
    """WCAG 2.2 contrast ratio between two relative luminances."""
    lighter, darker = max(first, second), min(first, second)
    return (lighter + 0.05) / (darker + 0.05)
