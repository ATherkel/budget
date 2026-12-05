# Copyright 2026 Therkel
"""What `sort` says about an answer's impact before it is saved."""

from collections import defaultdict
from dataclasses import fields
from datetime import date
from decimal import Decimal

from budget.inputs.rules import RuleConditions
from budget.sorting.impact import Impact, kind
from budget.suggesting import toml_string


def conditions(when: RuleConditions) -> str:
    """Say the conditions a rule sets as `rules.toml` writes them, `; ` apart.

    A list of patterns, any of which holds, is written as a TOML list.
    """
    said = []
    for field in fields(when):
        value = getattr(when, field.name)
        if value in (None, ()):
            continue
        if isinstance(value, tuple) and len(value) > 1:
            shown = "[" + ", ".join(map(_toml_value, value)) + "]"
        else:
            shown = _toml_value(value[0] if isinstance(value, tuple) else value)
        said.append(f"when.{field.name} = {shown}")
    return "; ".join(said)


def _toml_value(value: object) -> str:
    """Write one condition's value as `rules.toml` takes it.

    A date is a TOML date; text and amounts are quoted, as amounts must be.
    """
    return str(value) if isinstance(value, date) else toml_string(str(value))


def impact_lines(impact: Impact) -> tuple[str, ...]:
    """Say how many transactions each change touches, and the money moved.

    Money in and out are summed apart in each currency, never netted.
    """
    counts = (
        f"Newly sorted {len(impact.of('newly sorted'))}, "
        f"sorted differently {len(impact.of('sorted differently'))}, "
        f"made unknown {len(impact.of('made unknown'))}, "
        f"unchanged {impact.unchanged}"
    )
    lines = [counts]
    waiting = impact.of("waiting")
    if waiting:
        lines.append(f"Marked as transfer, waiting for the other leg: {len(waiting)}")
    # A claim waiting for its other leg moves no money yet.
    money_in: defaultdict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    money_out: defaultdict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for change in impact.changes:
        if kind(change) not in {None, "waiting"}:
            amount = change.transaction.amount
            (money_in if amount > 0 else money_out)[change.currency] += amount
    sides = ", ".join(
        f"in {money_in[currency]} {currency}, out {money_out[currency]} {currency}"
        for currency in sorted({*money_in, *money_out})
    )
    if sides:
        lines.append(f"Money affected: {sides}")
    return tuple(lines)


def ineffective_reason(impact: Impact, transaction_id: str) -> str:
    """Say why an answer sorts none of a group, from one member's outcome.

    The group shares its text, so the rules that hold one hold them all.
    """
    outcome = impact.after[transaction_id]
    if outcome.review_kind == "rule-conflict":
        # Rules in a conflict tie, so they share one priority.
        priority = impact.priorities[outcome.rule_ids[0]]
        joins = any(rule.rule_id in outcome.rule_ids for rule in impact.added)
        match = "would match" if joins else "match"
        why = (
            f"rules {listed(outcome.rule_ids)} {match} them at priority "
            f"{priority} and disagree"
        )
    else:
        why = f"they would stay unknown ({outcome.review_kind})"
    return f"This answer sorts none of them: {why}."


def listed(names: tuple[str, ...]) -> str:
    """Join names as a sentence does: `a, b and c`."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
