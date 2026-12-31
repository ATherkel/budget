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
