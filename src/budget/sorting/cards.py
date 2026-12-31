# Copyright 2026 Therkel
"""Cards that show transactions: a draft's changes, its matches, a group's rows."""

from collections.abc import Collection

from budget.gold.models import GoldTransaction
from budget.sorting.grouping import UNPAIRED
from budget.sorting.impact import Change, Impact, Outcome, kind
from budget.sorting.reports import INDENT
from budget.suggesting import toml_string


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
    if outcome.review_kind in UNPAIRED:
        return "Transfer claim: waiting for the other leg"
    if outcome.transaction_type == "unknown":
        conflict = outcome.review_kind == "rule-conflict"
        return "Unknown: rules disagree" if conflict else "Unknown"
    said = outcome.transaction_type.capitalize()
    if outcome.category_id is None:
        return said
    return f"{said}: {impact.names.get(outcome.category_id, outcome.category_id)}"


def _outcome(outcome: Outcome, impact: Impact) -> str:
    """Name a classification: its type, its category and the rules behind it."""
    words = [outcome.transaction_type]
    if outcome.category_id is not None:
        words.append(impact.names.get(outcome.category_id, outcome.category_id))
    if outcome.rule_ids:
        words.append("by " + ", ".join(outcome.rule_ids))
    return " ".join(words)
