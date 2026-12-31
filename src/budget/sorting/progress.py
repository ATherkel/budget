# Copyright 2026 Therkel
"""Report known and unknown money without netting currencies."""

from collections import defaultdict
from decimal import Decimal
from typing import TYPE_CHECKING

from budget.sorting.impact import totals
from budget.sorting.state import State
from budget.sorting.terminal import say

if TYPE_CHECKING:
    from budget.silver import Transaction


def progress(state: State, waiting: int) -> None:
    """Show counts and separate inflow and outflow coverage."""
    unknown = []
    known = []
    for row in state.rows:
        target = (
            unknown
            if state.gold[row.transaction_id].transaction_type == "unknown"
            else known
        )
        target.append(row)
    percent = 100 * len(known) // max(1, len(state.rows))
    say(f"{len(known)} sorted ({percent}%)  {len(unknown)} unknown  {waiting} waiting")
    amounts: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    classified: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for row in state.rows:
        key = (row.currency, "out" if row.amount < 0 else "in")
        amounts[key] += abs(row.amount)
        if state.gold[row.transaction_id].transaction_type != "unknown":
            classified[key] += abs(row.amount)
    for key, amount in sorted(amounts.items()):
        if amount:
            share = int(100 * classified[key] // amount)
            say(f"Money {key[1]} {min(99, share) if unknown else share}% {key[0]}")
    say(f"Sorted {totals(known) or '0'}  Remaining {totals(unknown) or '0'}")


def monthly(state: State) -> None:
    """Separate transfers and unknowns from ordinary cash flow."""
    months: dict[str, dict[str, list[Transaction]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for row in state.rows:
        kind = state.gold[row.transaction_id].transaction_type
        if kind == "refund":
            taxonomy = state.inputs.configuration.taxonomy
            category = taxonomy.categories[state.categories[row.transaction_id]]
            kind = taxonomy.groups[category.group_id].direction
        label = {
            "unknown": "Unknown",
            "transfer": "Transfers",
            "income": "Income",
            "expense": "Outgoing",
            "adjustment": "Adjustments",
        }[kind]
        months[row.transaction_date.isoformat()[:7]][label].append(row)
    for month, buckets in sorted(months.items()):
        say(month)
        for label in ("Income", "Outgoing", "Transfers", "Unknown", "Adjustments"):
            say(f"{label} {totals(buckets[label]) or '0'}")
