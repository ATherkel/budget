# Copyright 2026 Therkel
"""Suggest a category for each unknown transaction from the household's answers.

Plain counting over the transactions already sorted, with no model: a
suggestion's confidence is the share of its past matches that agree.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from budget.profiles import Profile
from budget.sorting import SortTransaction, unknown_transactions


@dataclass(frozen=True)
class Suggestion:
    """The category past answers point to, and how many of them agree."""

    category_id: str
    agree: int
    matches: int

    @property
    def confidence(self) -> Fraction:
        """The share of past matches that agree."""
        return Fraction(self.agree, self.matches)


@dataclass(frozen=True)
class Suggested:
    """One unknown transaction and the suggestion it gets, if any."""

    transaction: SortTransaction
    suggestion: Suggestion | None


def suggestions(profile: Profile) -> tuple[Suggested, ...]:
    """Give each unknown transaction of the current publication its suggestion."""
    return tuple(Suggested(t, None) for t in unknown_transactions(profile))


@dataclass(frozen=True)
class Tier:
    """A band of confidence, from `lowest` up to the next band."""

    name: str
    lowest: Fraction


TIERS: Sequence[Tier] = (
    Tier("90% or more agree", Fraction(9, 10)),
    Tier("70% to 89% agree", Fraction(7, 10)),
    Tier("under 70% agree", Fraction(0)),
)


def tier_of(suggestion: Suggestion) -> Tier:
    """Return the highest band the suggestion's confidence reaches."""
    return next(t for t in TIERS if suggestion.confidence >= t.lowest)


def counts(profile: Profile) -> str:
    """Write how many unknowns, and how much money, each tier holds."""
    suggested = suggestions(profile)
    by_tier: Mapping[str, list[SortTransaction]] = {t.name: [] for t in TIERS}
    unsuggested: list[SortTransaction] = []
    for item in suggested:
        if item.suggestion is None:
            unsuggested.append(item.transaction)
        else:
            by_tier[tier_of(item.suggestion).name].append(item.transaction)
    unknown = [item.transaction for item in suggested]
    return (
        f"{_summary(unknown, kind='unknown ')}\n"
        + "".join(
            f"  Suggested, {name}: {_summary(transactions)}\n"
            for name, transactions in by_tier.items()
        )
        + f"  No suggestion: {_summary(unsuggested)}\n"
    )


def _summary(transactions: Sequence[SortTransaction], kind: str = "") -> str:
    """Count the transactions, with the money they move out and in."""
    out = -sum((t.amount for t in transactions if t.amount < 0), Decimal(0))
    money_in = sum((t.amount for t in transactions if t.amount > 0), Decimal(0))
    noun = "transaction" if len(transactions) == 1 else "transactions"
    return f"{len(transactions)} {kind}{noun}, {out:.2f} DKK out, {money_in:.2f} DKK in"
