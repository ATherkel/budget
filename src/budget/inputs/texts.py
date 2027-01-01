# Copyright 2026 Therkel
"""How a rule's text patterns and a description are folded and normalised."""

import re
from functools import lru_cache


def fold(text: str) -> str:
    """Fold text as a literal pattern matches it: without its case.

    The one fold both sides of a match use, so a pattern and a description can
    never be folded two different ways; `casefold`, unlike `lower`, also
    makes "ß" and "SS" one text.
    """
    return text.casefold()


# A run of digits, with the separators a date or a number carries between them.
_NUMBERS = re.compile(r"\d+(?:[./:-]\d+)*")


@lru_cache(maxsize=16384)
def normalise(description: str) -> str:
    """Normalise a description: case folded, numbers and dates gone, spaces single.

    Descriptions that differ only in a date, an amount or a reference number
    normalise to one text, which `description_normalised` tests. A
    classification normalises each description once for every rule, so the
    recent ones are kept.
    """
    return " ".join(_NUMBERS.sub(" ", fold(description)).split())


def keeps_a_letter(text: str) -> bool:
    """Say whether a text keeps a letter once normalised.

    One that keeps none, such as "123456" or "250,00", normalises to a text
    unrelated references share, so it tells them apart no better than nothing.
    """
    return any(character.isalpha() for character in normalise(text))
