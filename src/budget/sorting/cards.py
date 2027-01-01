# Copyright 2026 Therkel
"""Cards that show transactions: a draft's changes, its matches, a group's rows."""

from collections import Counter
from collections.abc import Collection, Sequence

from budget.gold.models import GoldTransaction
from budget.sorting.grouping import UNPAIRED
from budget.sorting.impact import Change, Impact, Outcome, kind
from budget.sorting.menus import ask, heading, keys, paged
from budget.sorting.reports import INDENT, amounts, say
from budget.suggesting import toml_string

_SORTED = "ALREADY-SORTED TRANSACTIONS THAT WOULD CHANGE"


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


def preview(impact: Impact, members: set[str], *, pairs: bool = False) -> None:
    """Show direct matches separately from the classifier's actual changes."""
    total = len(impact.matched)
    inside = len(impact.matched.keys() & members)
    rule, where, more = (
        ("rules", "the ticked pairs", "[l] List the changes")
        if pairs
        else ("rule", "this group", "[6] Inspect direct and changed rows")
    )
    noun = "transaction" if total == 1 else "transactions"
    say(
        "",
        heading("WHAT WOULD CHANGE"),
        *impact_lines(impact),
        f"Direct matches: the {rule} would match {total} {noun} directly: "
        f"{inside} in {where} and {total - inside} elsewhere.",
        "",
        heading(_SORTED),
        *sorted_cards(impact, shown=2, more=more),
    )


def inspect_rows(
    impact: Impact | None, members: set[str], *, pairs: bool = False
) -> None:
    """Page through matches and indirect changes with provenance."""
    if impact is None:
        say("Nothing to inspect: the input files do not load.")
        return
    rows = impact.of_sorted if pairs else impact.rows
    if not rows:
        say("No matching transactions.")
        return
    title = _SORTED if pairs else "ALL MATCHES AND CLASSIFICATION CHANGES"
    paged(
        title,
        [detail_card(row, impact, members) for row in rows],
        "Changes: " if pairs else "Impact: ",
        size=3,
        mode="inspect",
    )


def confirm(impact: Impact | None, members: set[str], *, pairs: bool = False) -> str:
    """Ask before changing sorted rows. Batch answers always need confirmation."""
    if not pairs and (impact is None or not impact.of_sorted):
        return "y"
    while True:
        if pairs:
            say(keys("[y] save  [b] back"))
            typed = ask("Save: ", 0, "ylb")
        else:
            typed = (
                input("[y] save  [l] list every change  [b] back  [n] cancel: ")
                .strip()
                .lower()
            )
        if typed != "l":
            return typed
        inspect_rows(impact, members, pairs=pairs)


def impact_lines(impact: Impact) -> tuple[str, ...]:
    """Say how many transactions each change touches, and the money moved.

    Money in and out are summed apart in each currency, never netted.
    """
    counts = Counter(kind(c) for c in impact.rows if kind(c))
    lines = [
        (
            f"Newly sorted {counts['newly sorted']}, "
            f"sorted differently {counts['sorted differently']}, "
            f"made unknown {counts['made unknown']}, "
            f"unchanged {len(impact.after) - counts.total()}"
        )
    ]
    if waiting := counts["waiting"]:
        lines.append(f"Marked as transfer, waiting for the other leg: {waiting}")
    sides = amounts(
        (c.currency, c.transaction.amount)
        for c in impact.rows
        if kind(c) not in {None, "waiting"}
    )
    if sides:
        lines.append(f"Money affected: {sides}")
    return tuple(lines)


def ineffective_lines(
    impact: Impact, transaction_ids: Sequence[str]
) -> tuple[str, ...]:
    """Say why an answer sorts none of a group, for each reason among its members.

    Rules also test accounts, amounts and dates, so members sharing a text
    can stay unknown for different reasons. One reason is said in one line.
    """
    reasons = Counter(_why(impact.after[i], impact) for i in transaction_ids)
    lead = "This answer sorts none of them:"
    if len(reasons) == 1:
        return (f"{lead} {next(iter(reasons))[0]}.",)
    return (
        lead,
        *(
            f"{INDENT}{count} of them{suffix}."
            for (_, suffix), count in reasons.items()
        ),
    )


def _why(outcome: Outcome, impact: Impact) -> tuple[str, str]:
    """Supply a sentence and a suffix for a counted subset of the group."""
    if outcome.review_kind == "rule-conflict":
        priority = impact.rules[outcome.rule_ids[0]].priority
        verb = "would match" if impact.added.intersection(outcome.rule_ids) else "match"
        reason = (
            f"rules {listed(outcome.rule_ids)} {verb} them at priority "
            f"{priority} and disagree"
        )
        return reason, f": {reason}"
    reason = (
        "have a zero amount, which has no direction, so no category sorts them"
        if outcome.review_kind == "sign-mismatch"
        else "would stay unknown"
    )
    return f"they {reason}", f" {reason}"


def listed(names: tuple[str, ...]) -> str:
    """Join names as a sentence does: `a, b and c`."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
