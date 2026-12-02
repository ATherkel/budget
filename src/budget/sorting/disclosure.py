# Copyright 2026 Therkel
"""What `sort` says about an answer's impact before it is saved."""

from collections import defaultdict
from decimal import Decimal

from budget.inputs.rules import AssignCategory, Rule
from budget.sorting.impact import Impact, kind


def impact_lines(impact: Impact) -> tuple[str, ...]:
    """Say what the added rules match in future, the counts and the money moved.

    Money in and out are summed apart in each currency, never netted.
    """
    lines = [_future(rule, impact) for rule in impact.added]
    lines.append(
        f"Newly sorted {len(impact.of('newly sorted'))}, "
        f"sorted differently {len(impact.of('sorted differently'))}, "
        f"made unknown {len(impact.of('made unknown'))}, "
        f"unchanged {impact.unchanged}"
    )
    money_in: defaultdict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    money_out: defaultdict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for change in impact.changes:
        if kind(change) is not None:
            amount = change.transaction.amount
            (money_in if amount > 0 else money_out)[change.currency] += amount
    sides = ", ".join(
        f"in {money_in[currency]} {currency}, out {money_out[currency]} {currency}"
        for currency in sorted({*money_in, *money_out})
    )
    if sides:
        lines.append(f"Money affected: {sides}")
    return tuple(lines)


def _future(rule: Rule, impact: Impact) -> str:
    """Say which future transactions a rule matches, and what it makes them."""
    texts = " or ".join(f'"{text}"' for text in rule.when.description_normalised)
    match rule.then:
        case AssignCategory(category_id=category_id):
            outcome = f"sorted as {impact.names.get(category_id, category_id)}"
        case _:
            outcome = "marked as transfer"
    return (
        f"Future transactions whose normalised description is {texts} "
        f"are {outcome} too."
    )
