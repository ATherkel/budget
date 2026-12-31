# Copyright 2026 Therkel
"""The text a sorted rule matches descriptions with: its strategy and pattern."""

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import override

from budget.sorting.grouping import UnknownGroup
from budget.suggesting import toml_string


class Strategy(StrEnum):
    """How a rule's text is compared with a description."""

    EXACT = "exact"
    CONTAINS = "contains"
    STARTS_WITH = "starts with"
    REGEX = "regex"
    NORMALISED = "normalised"


@dataclass(frozen=True)
class TextMatch:
    """The text a rule matches descriptions with, and how."""

    strategy: Strategy
    pattern: str

    @override
    def __str__(self) -> str:
        """Say it as the draft shows it, such as `contains "netto"`."""
        return f'{self.strategy} "{self.pattern}"'


def group_text(group: UnknownGroup) -> TextMatch:
    """Return the text a group's own rule matches: normalised, or exact without it.

    A description that normalises to no letters is matched by its exact text.
    """
    return TextMatch(Strategy.EXACT if group.exact else Strategy.NORMALISED, group.key)


def invalid(text: TextMatch) -> str | None:
    """Say why the text cannot make a rule, empty or a bad regex, or `None`.

    A regex is compiled as a rule applies it: ignoring case.
    """
    if not text.pattern:
        return "enter at least one character"
    if text.strategy is not Strategy.REGEX:
        return None
    try:
        re.compile(text.pattern, re.IGNORECASE)
    except re.error as error:
        return f"{error}; check the regular-expression syntax and try again"
    return None


def condition(text: TextMatch) -> str:
    """Return the rule's `when` line for its text.

    Exact text is a regex of the escaped text, anchored at the very start and
    end, since `$` would also match before a final newline.
    """
    pattern = text.pattern
    match text.strategy:
        case Strategy.EXACT:
            key, pattern = "description_regex", rf"\A{re.escape(pattern)}\Z"
        case Strategy.CONTAINS:
            key = "description_contains"
        case Strategy.STARTS_WITH:
            key = "description_starts_with"
        case Strategy.REGEX:
            key = "description_regex"
        case Strategy.NORMALISED:
            key = "description_normalised"
    return f"when.{key} = {toml_string(pattern)}"
