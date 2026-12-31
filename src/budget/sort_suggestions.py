# Copyright 2026 Therkel
"""Suggest a category for each unknown transaction from the household's answers.

Plain counting over the transactions already sorted, with no model: a
suggestion's confidence is the share of its past matches that agree.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction

from budget.analytics import NothingPublishedError
from budget.gold.store import GoldStore
from budget.inputs import load_configuration
from budget.profiles import Profile
from budget.silver.store import SilverStore
from budget.sorting import (
    Group,
    SortTransaction,
    groups,
    shop_name,
    unknown_transactions,
)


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
    """Give each unknown transaction of the current publication its suggestion.

    A word of the unknown's shop name points to the categories of the sorted
    transactions whose shop names hold it too. The word whose matches agree
    the most wins, and the one with more matches breaks a tie. With no word
    to go by, the bank's labels point the same way: to the categories of the
    sorted transactions the bank labelled alike.
    """
    evidence = _Evidence.of(profile)
    return tuple(
        Suggested(t, evidence.suggest(t.description, [t]))
        for t in unknown_transactions(profile)
    )


@dataclass(frozen=True)
class SuggestedGroup:
    """One group of unknowns and the suggestion its shop name gets, if any."""

    group: Group
    suggestion: Suggestion | None


def group_suggestions(profile: Profile) -> tuple[SuggestedGroup, ...]:
    """Give each group of unknowns, in sorting order, its suggestion.

    The group's shop name is its words, and the bank labels of all its
    transactions are its labels.
    """
    evidence = _Evidence.of(profile)
    return tuple(
        SuggestedGroup(g, evidence.suggest(g.name, g.transactions))
        for g in groups(profile)
    )


type _Labels = tuple[str | None, str | None]
_UNLABELLED: _Labels = (None, None)


@dataclass(frozen=True)
class _Evidence:
    """The categories of the sorted transactions, by word and by bank labels."""

    labels: Mapping[str, _Labels]
    by_word: Mapping[str, Counter[str]]
    by_labels: Mapping[_Labels, Counter[str]]

    @classmethod
    def of(cls, profile: Profile) -> "_Evidence":
        """Count the current publication's sorted transactions."""
        labels = _bank_labels(profile)
        by_word: dict[str, Counter[str]] = defaultdict(Counter)
        by_labels: dict[_Labels, Counter[str]] = defaultdict(Counter)
        for transaction_id, description, category_id in _sorted(profile):
            for word in _words(description):
                by_word[word][category_id] += 1
            if labels[transaction_id] != _UNLABELLED:
                by_labels[labels[transaction_id]][category_id] += 1
        return cls(labels, by_word, by_labels)

    def suggest(
        self, text: str, transactions: Iterable[SortTransaction]
    ) -> Suggestion | None:
        """Suggest by the words of `text`, or else by the transactions' labels."""
        pairs = {self.labels[t.transaction_id] for t in transactions} - {_UNLABELLED}
        return _best(
            self.by_word[w] for w in _words(text) if w in self.by_word
        ) or _best([sum((self.by_labels.get(p, Counter()) for p in pairs), Counter())])


def _bank_labels(profile: Profile) -> Mapping[str, _Labels]:
    """Return each transaction's bank category and subcategory, folded."""
    with SilverStore(profile, read_only=True) as silver:
        facts = silver.read().transactions
    return {
        t.transaction_id: (_fold(t.bank_category), _fold(t.bank_subcategory))
        for t in facts
    }


def _fold(label: str | None) -> str | None:
    """Fold a label's case and spacing, so the bank's spellings compare alike."""
    return None if label is None else " ".join(label.split()).casefold() or None


def _sorted(profile: Profile) -> list[tuple[str, str, str]]:
    """Return the id, text and category of each transaction sorted into one.

    A transaction an unsure rule sorted is left out: a guess teaches nothing.
    """
    unsure = {
        rule.rule_id
        for rule in load_configuration(profile).rules.values()
        if rule.unsure
    }
    with GoldStore(profile, read_only=True) as store:
        publication = store.current()
        if publication is None:
            raise NothingPublishedError
        gold = store.open(publication.publication_id)
        transactions = gold.transactions(
            start_date=date.min, end_date=date.max, account_ids=None
        )
        allocations = gold.category_allocations(
            start_date=date.min, end_date=date.max, account_ids=None
        )
    categories: dict[str, set[str]] = defaultdict(set)
    for allocation in allocations:
        categories[allocation.transaction_id].add(allocation.category_id)
    return [
        (t.transaction_id, t.description, next(iter(categories[t.transaction_id])))
        for t in transactions
        if len(categories[t.transaction_id]) == 1
        and not unsure.intersection(t.classification.rule_ids)
    ]


def _words(description: str) -> set[str]:
    """Return the folded words of the shop a description names."""
    return {word.casefold().strip(".,:;") for word in shop_name(description).split()}


def _best(evidence: Iterable[Counter[str]]) -> Suggestion | None:
    """Return the strongest suggestion the words' past matches make, if any."""
    found = [
        Suggestion(category_id, agree, counter.total())
        for counter in evidence
        for category_id, agree in counter.most_common(1)
    ]
    if not found:
        return None
    return max(found, key=lambda s: (s.confidence, s.matches))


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
