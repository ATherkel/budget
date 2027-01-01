# Copyright 2026 Therkel
"""The current publication's unknowns, grouped by their normalised description."""

from collections import Counter, defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final

from budget.analytics import NothingPublishedError
from budget.gold.models import ClassificationReviewItem, GoldTransaction
from budget.gold.store import GoldStore
from budget.inputs.texts import keeps_a_letter, normalise
from budget.profiles import Profile


@dataclass(frozen=True)
class UnknownGroup:
    """The unknown transactions that share one normalised description.

    A description that normalises to nothing, such as a bare reference number
    or date, would share that empty text with every other one; its group is
    instead the transactions with exactly its text, and `exact` says so.
    """

    key: str
    transactions: list[GoldTransaction]
    currencies: Mapping[str, str]
    transfer_pairs: int

    @property
    def ids(self) -> set[str]:
        """Transaction IDs in this group."""
        return {t.transaction_id for t in self.transactions}

    @property
    def exact(self) -> bool:
        """Numeric descriptions must match literally."""
        return not keeps_a_letter(self.transactions[0].description)

    @property
    def sums(self) -> Mapping[str, Decimal]:
        """Net amounts by currency."""
        totals: defaultdict[str, Decimal] = defaultdict(Decimal)
        for t in self.transactions:
            totals[self.currencies[t.account_id]] += t.amount
        return totals


type Pair = tuple[GoldTransaction, GoldTransaction]
UNPAIRED: Final = frozenset({"unmatched-transfer", "ambiguous-transfer"})


def group_key(t: GoldTransaction) -> str:
    """Keep the original text if normalisation removes every letter."""
    return normalise(t.description) if keeps_a_letter(t.description) else t.description


@dataclass
class Queue:
    """One view of the groups and transfer pairs offered together."""

    groups: list[UnknownGroup]
    pairs: list[Pair]
    waiting: set[str]
    conflicts: dict[str, tuple[str, ...]]

    previous: UnknownGroup | None

    def is_remainder(self, group: UnknownGroup) -> bool:
        """Check whether a narrowed answer left part of its group."""
        last = self.previous
        return (
            last is not None
            and last.key == group.key
            and len(group.transactions) < len(last.transactions)
        )

    def next_group(
        self, skipped: Collection[str], focus: str | None
    ) -> UnknownGroup | None:
        """Prefer the reopened group or remainder if it still needs an answer."""
        left = [
            g for g in self.groups if g.key not in skipped and not g.ids <= self.waiting
        ]
        return next((g for g in left if g.key == focus), next(iter(left), None))


def queue(profile: Profile, previous: UnknownGroup | None = None) -> Queue:
    """Read the publication once for the group question and its submenus."""
    transactions, currencies, reviews = published(profile)
    unknown = [t for t in transactions if t.transaction_type == "unknown"]
    grouped: defaultdict[str, list[GoldTransaction]] = defaultdict(list)
    for t in sorted(
        unknown, key=lambda t: (t.transaction_date, t.account_id, t.account_sequence)
    ):
        grouped[group_key(t)].append(t)
    pairs = sorted(
        _transfer_pairs(unknown), key=lambda p: (p[0].transaction_date, p[1].amount)
    )
    counts = Counter(key for pair in pairs for key in {group_key(t) for t in pair})
    groups = [
        UnknownGroup(key, rows, currencies, counts[key])
        for key, rows in grouped.items()
    ]
    conflicts = {
        tid: item.rule_ids
        for item in reviews
        if item.kind == "rule-conflict"
        for tid in item.transaction_ids
    }
    return Queue(
        sorted(groups, key=_order), pairs, waiting(reviews), conflicts, previous
    )


def _order(group: UnknownGroup) -> tuple[bool, Decimal, int, str]:
    """Order groups holding a transfer pair first, then by the money they move.

    A tie goes to the bigger group, then by text.
    """
    moved = sum((abs(t.amount) for t in group.transactions), Decimal(0))
    return not group.transfer_pairs, -moved, -len(group.transactions), group.key


def _transfer_pairs(transactions: Sequence[GoldTransaction]) -> tuple[Pair, ...]:
    """Pair the transactions that look like one transfer between two accounts.

    A pair is money out of one account and the same amount into another on
    the same day, whatever their texts. Each transaction is in one pair at
    most; each pair is its money out, then its money in.
    """
    unpaired = [t for t in transactions if t.amount > 0]
    pairs = []
    for out in (t for t in transactions if t.amount < 0):
        leg = next(
            (
                t
                for t in unpaired
                if t.amount == -out.amount
                and t.transaction_date == out.transaction_date
                and t.account_id != out.account_id
            ),
            None,
        )
        if leg is not None:
            unpaired.remove(leg)
            pairs.append((out, leg))
    return tuple(pairs)


def published(
    profile: Profile,
) -> tuple[
    tuple[GoldTransaction, ...], Mapping[str, str], Sequence[ClassificationReviewItem]
]:
    """Return the current publication's transactions and each account's currency."""
    if not profile.gold_store.exists():
        raise NothingPublishedError
    with GoldStore(profile, read_only=True) as store:
        publication = store.current()
        if publication is None:
            raise NothingPublishedError
        gold = store.open(publication.publication_id)
        transactions = gold.transactions(
            start_date=date.min, end_date=date.max, account_ids=None
        )
        currencies = {
            account.account_id: account.currency for account in gold.accounts()
        }
        reviews = store.classification_reviews()
        if reviews is None:
            raise NothingPublishedError
    return tuple(transactions), currencies, reviews.items


def waiting(reviews: Sequence[ClassificationReviewItem]) -> set[str]:
    """Collect transfer claims still waiting for the other leg."""
    return {i for r in reviews if r.kind in UNPAIRED for i in r.transaction_ids}
