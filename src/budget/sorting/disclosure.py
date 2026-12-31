# Copyright 2026 Therkel
"""What `sort` says about an answer's impact before it is saved."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, fields
from datetime import date
from decimal import Decimal

from budget.inputs.rules import RuleConditions
from budget.sorting.impact import Impact, Outcome, kind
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


def ineffective_lines(
    impact: Impact, transaction_ids: Sequence[str]
) -> tuple[str, ...]:
    """Say why an answer sorts none of a group, for each reason among its members.

    Rules also test accounts, amounts and dates, so members sharing a text
    can stay unknown for different reasons. One reason is said in one line.
    """
    reasons: defaultdict[_Reason, int] = defaultdict(int)
    for transaction_id in transaction_ids:
        reasons[_why(impact.after[transaction_id], impact)] += 1
    if len(reasons) == 1:
        return (f"This answer sorts none of them: {next(iter(reasons)).alone}.",)
    return (
        "This answer sorts none of them:",
        *(f"{INDENT}{why.of(f'{count} of them')}." for why, count in reasons.items()),
    )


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
