# Copyright 2026 Therkel
"""The categories a sort answer can name, each with its number.

A category's number is its place in `taxonomy.toml`, counted from 001. A new
category is appended, so the numbers already shown never move.
"""

from dataclasses import dataclass

from budget.inputs import load_configuration
from budget.inputs.taxonomy import Category
from budget.profiles import Profile


@dataclass(frozen=True)
class Numbered:
    """One category and the number that picks it."""

    number: int
    category: Category

    @property
    def line(self) -> str:
        """The category as the list shows it: `[007] Name (id)`."""
        return f"[{self.number:03d}] {self.category.name} ({self.category.category_id})"


def numbered(profile: Profile) -> tuple[Numbered, ...]:
    """Return every category with its number, in `taxonomy.toml` order."""
    categories = load_configuration(profile).taxonomy.categories.values()
    return tuple(Numbered(n, c) for n, c in enumerate(categories, start=1))


class NoSuchNumberError(LookupError):
    """An all-digit answer that no category's number is."""

    def __init__(self, number: int) -> None:
        """Say so, and where the numbers are."""
        super().__init__(f"No category has number {number}; ? lists them.")


def category_for(profile: Profile, answer: str) -> str:
    """Return the category ID an answer names when it is a number.

    Any other answer comes back as it is. An exact ID wins first, so an
    all-digit ID still picks itself.
    """
    listed = numbered(profile)
    if any(n.category.category_id == answer for n in listed) or not answer.isdigit():
        return answer
    for n in listed:
        if n.number == int(answer):
            return n.category.category_id
    raise NoSuchNumberError(int(answer))


def search(profile: Profile, text: str) -> tuple[Numbered, ...]:
    """Return the categories whose name or ID holds `text`, with their numbers.

    Empty text matches every category. Case is ignored.
    """
    wanted = text.strip().casefold()
    return tuple(
        n
        for n in numbered(profile)
        if wanted in n.category.name.casefold() or wanted in n.category.category_id
    )
