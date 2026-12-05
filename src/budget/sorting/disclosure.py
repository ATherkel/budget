# Copyright 2026 Therkel
"""What `sort` says about an answer's impact before it is saved."""

from collections import defaultdict
from collections.abc import Collection
from dataclasses import fields
from datetime import date
from decimal import Decimal

from budget.gold.models import GoldTransaction
from budget.inputs.rules import RuleConditions
from budget.sorting.impact import WAITING, Change, Impact, Outcome, kind
from budget.sorting.reports import INDENT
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


def sorted_cards(impact: Impact, *, shown: int, more: str) -> tuple[str, ...]:
    """Show the changes to transactions already sorted as cards, apart from the rest.

    The first `shown` are cards with no IDs; `more` says how to see the rest.
    """
    changed = impact.of_sorted
    if not changed:
        return ("None.",)
    noun = "transaction" if len(changed) == 1 else "transactions"
    lines: list[str] = [f"{INDENT}Count: {len(changed)} {noun} in total."]
    for number, change in enumerate(changed[:shown], start=1):
        t = change.transaction
        lines += [
            "",
            f"{INDENT}Change: {number} of {len(changed)}",
            f"{INDENT}Date: {t.transaction_date}",
            f"{INDENT}Account: {t.account_id}",
            f"{INDENT}Amount: {t.amount} {change.currency}",
            f"{INDENT}Description: {toml_string(t.description)}",
            f"{INDENT}Now: {_plainly(change.before, impact)}",
            f"{INDENT}After: {_plainly(change.after, impact)}",
        ]
        if t.transaction_id not in impact.matched:
            lines.append(f"{INDENT}Why: {_indirectly(change)}")
    if len(changed) > shown:
        lines.append(f"{len(changed) - shown} more can be inspected with {more}.")
    return tuple(lines)


def transaction_card(transaction: GoldTransaction, currency: str) -> tuple[str, ...]:
    """Show one transaction in full: its ID, text, date, account and amount."""
    t = transaction
    direction = "incoming" if t.amount > 0 else "outgoing"
    return (
        t.transaction_id,
        f"{INDENT}Description: {toml_string(t.description)}",
        f"{INDENT}Booked / account: {t.transaction_date}; {t.account_id}",
        f"{INDENT}Amount / direction: {t.amount} {currency}; {direction}",
    )


def detail_card(change: Change, impact: Impact, members: Collection[str]) -> str:
    """Show one matched or changed transaction in full, IDs and rules included.

    `members` are the group's own transactions. The other leg of a claimed
    transfer says why it changes though the rule does not match it.
    """
    t = change.transaction
    direct = t.transaction_id in impact.matched
    match = (
        "Directly matched by the new rule."
        if direct
        else "Not matched directly; changed by an indirect effect."
    )
    inside = t.transaction_id in members
    lines = [
        *transaction_card(t, change.currency),
        f"{INDENT}Match: {match}",
        f"{INDENT}Location: {'selected group' if inside else 'outside selected group'}",
    ]
    if not direct and change.after.transaction_type == "transfer":
        lines.append(
            f"{INDENT}Why: This is the other side of the transfer claimed by the rule."
        )
    lines += [
        f"{INDENT}Change: {kind(change) or 'unchanged'}",
        f"{INDENT}Now · full provenance: {_outcome(change.before, impact)}",
        f"{INDENT}After · full provenance: {_outcome(change.after, impact)}",
    ]
    return "\n".join(lines)


def _indirectly(change: Change) -> str:
    """Say why a transaction the rule does not match changes all the same."""
    if change.after.transaction_type == "transfer":
        return (
            "The new rule claims the other transaction as a transfer, and this "
            "transaction is now paired as its counterpart."
        )
    return (
        "The rule did not match this transaction directly, but another "
        "classification effect changes it."
    )


def _plainly(outcome: Outcome, impact: Impact) -> str:
    """Name a classification as a person would: its type and category, no rules."""
    if outcome.review_kind in WAITING:
        return "Transfer claim: waiting for the other leg"
    if outcome.transaction_type == "unknown":
        conflict = outcome.review_kind == "rule-conflict"
        return "Unknown: rules disagree" if conflict else "Unknown"
    said = outcome.transaction_type.capitalize()
    if outcome.category_id is None:
        return said
    return f"{said}: {impact.names.get(outcome.category_id, outcome.category_id)}"


def change_line(change: Change, impact: Impact) -> str:
    """Show one changed transaction: what it was and becomes, and by which rules."""
    t = change.transaction
    return (
        f"{INDENT}{t.transaction_date}  {t.account_id}  {t.amount}  "
        f"{t.description}: was {_outcome(change.before, impact)}, "
        f"now {_outcome(change.after, impact)}"
    )


def _outcome(outcome: Outcome, impact: Impact) -> str:
    """Name a classification: its type, its category and the rules behind it."""
    words = [outcome.transaction_type]
    if outcome.category_id is not None:
        words.append(impact.names.get(outcome.category_id, outcome.category_id))
    if outcome.rule_ids:
        words.append("by " + ", ".join(outcome.rule_ids))
    return " ".join(words)
