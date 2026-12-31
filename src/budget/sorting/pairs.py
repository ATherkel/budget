# Copyright 2026 Therkel
"""Same-day transfer hints. Only Gold can settle the actual pairs."""

from collections import defaultdict
from typing import TYPE_CHECKING

from budget.inputs.rules import normalized
from budget.silver import Transaction
from budget.sorting.draft import Draft
from budget.sorting.impact import example
from budget.sorting.terminal import ask, say

if TYPE_CHECKING:
    from datetime import date
    from decimal import Decimal

type Pair = tuple[Transaction, Transaction]


def candidates(rows: list[Transaction]) -> list[Pair]:
    """Index by amount, date and currency before comparing accounts."""
    incoming: dict[tuple[date, str, Decimal], list[Transaction]] = defaultdict(list)
    for row in rows:
        if row.amount > 0:
            incoming[row.transaction_date, row.currency, row.amount].append(row)
    return [
        (row, other)
        for row in rows
        if row.amount < 0
        for other in incoming[row.transaction_date, row.currency, -row.amount]
        if other.account_id != row.account_id
    ]


def combined(pairs: list[Pair], selected: set[int]) -> Draft:
    """Generate one claim per distinct selected text."""
    texts = tuple(
        dict.fromkeys(
            normalized(r.description) for i in sorted(selected) for r in pairs[i - 1]
        )
    )
    say("Shared texts also match other transactions, including deselected pairs.")
    ids = frozenset(r.transaction_id for i in selected for r in pairs[i - 1])
    return Draft(texts[0], "", batch=texts, selected=ids)


def select(pairs: list[Pair]) -> Draft | None:
    """Toggle suggested pairs and collect their shared texts."""
    if not pairs:
        say("No possible pairs.")
        return None
    selected = set(range(1, len(pairs) + 1))
    while True:
        for i, (left, right) in enumerate(pairs, 1):
            tick = "x" if i in selected else " "
            say(f"[{tick}] {i}  {example(left)}  /  {example(right)}")
        key = ask("Number toggles, Enter previews, b back")
        if key.casefold() == "b":
            return None
        if (
            key.isdecimal()
            and len(key) <= len(str(len(pairs)))
            and 1 <= int(key) <= len(pairs)
        ):
            selected.symmetric_difference_update({int(key)})
        elif not key and selected:
            return combined(pairs, selected)
        else:
            say("Select at least one pair using its number.")
