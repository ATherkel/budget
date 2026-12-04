# Copyright 2026 Therkel
"""What `sort` says about an answer's impact before it is saved."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from budget.inputs.rules import AssignCategory, Rule
from budget.sorting.impact import Change, Impact, Outcome, kind
from budget.sorting.reports import INDENT


def impact_lines(impact: Impact, matched: str) -> tuple[str, ...]:
    """Say what the added rules match in future, the counts and the money moved.

    `matched` says which descriptions the answer's rule matches, as
    "description is exactly ..." does. Money in and out are summed apart in
    each currency, never netted.
    """
    lines = [_future(rule, impact, matched) for rule in impact.added]
    lines.append(
        f"Newly sorted {len(impact.of('newly sorted'))}, "
        f"sorted differently {len(impact.of('sorted differently'))}, "
        f"made unknown {len(impact.of('made unknown'))}, "
        f"unchanged {impact.unchanged}"
    )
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


def ineffective_lines(
    impact: Impact, transaction_ids: Sequence[str]
) -> tuple[str, ...]:
    """Say why an answer sorts none of a group, for each reason among its members.

    Rules also test accounts, amounts and dates, so members sharing a text
    can stay unknown for different reasons.
    """
    reasons: defaultdict[_Reason, int] = defaultdict(int)
    for transaction_id in transaction_ids:
        reasons[_why(impact.after[transaction_id], impact)] += 1
    if len(reasons) == 1:
        lines = [f"This answer sorts none of them: {next(iter(reasons)).alone}."]
    else:
        lines = ["This answer sorts none of them:"]
        lines += [
            f"{INDENT}{why.of(f'{count} of them')}." for why, count in reasons.items()
        ]
    conflicted = any(
        impact.after[t].review_kind == "rule-conflict" for t in transaction_ids
    )
    lines.append(
        "Nothing was written. Change or remove one of those rules in "
        "rules.toml, or type s to skip."
        if conflicted
        else "Nothing was written. Type t for a transfer, or s to skip."
    )
    return tuple(lines)


@dataclass(frozen=True)
class _Reason:
    """Why some members stay unknown: a predicate, or a clause of its own."""

    text: str
    # A clause names its own subject, such as the rules; a predicate needs one.
    clause: bool = False

    def of(self, subject: str) -> str:
        """Say the reason about some members, such as "2 of them"."""
        return f"{subject}: {self.text}" if self.clause else f"{subject} {self.text}"

    @property
    def alone(self) -> str:
        """Say the reason about every member."""
        return self.text if self.clause else f"they {self.text}"


def _why(outcome: Outcome, impact: Impact) -> _Reason:
    """Say in plain words why a transaction stays unknown with the answer."""
    match outcome.review_kind:
        case "rule-conflict":
            # Rules in a conflict tie, so they share one priority.
            priority = impact.priorities[outcome.rule_ids[0]]
            joins = any(rule.rule_id in outcome.rule_ids for rule in impact.added)
            match = "would match" if joins else "match"
            return _Reason(
                f"rules {listed(outcome.rule_ids)} {match} them at priority "
                f"{priority} and disagree",
                clause=True,
            )
        case "sign-mismatch":
            return _Reason(
                "have a zero amount, which has no direction, so no category sorts them"
            )
        case _:
            return _Reason("would stay unknown")


def listed(names: tuple[str, ...]) -> str:
    """Join names as a sentence does: `a, b and c`."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def sorted_lines(impact: Impact) -> tuple[str, ...]:
    """List the changes to transactions already sorted, apart from the rest."""
    changed = impact.of_sorted
    noun = "transaction" if len(changed) == 1 else "transactions"
    return (
        f"It also changes {len(changed)} {noun} already sorted:",
        *(change_line(change, impact) for change in changed),
    )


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


def _future(rule: Rule, impact: Impact, matched: str) -> str:
    """Say which future transactions a rule matches, and what it makes them."""
    match rule.then:
        case AssignCategory(category_id=category_id):
            outcome = f"sorted as {impact.names.get(category_id, category_id)}"
        case _:
            outcome = "marked as transfer"
    return f"Future transactions whose {matched} are {outcome} too."
