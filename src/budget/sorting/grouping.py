# Copyright 2026 Therkel
"""The current publication's unknowns, grouped by their normalised description."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Final

from budget.analytics import NothingPublishedError
from budget.gold.models import ClassificationReviewItem, GoldTransaction
from budget.gold.store import GoldStore
from budget.inputs.rules import normalise
from budget.profiles import Profile


@dataclass(frozen=True)
class UnknownGroup:
    """The unknown transactions that share one normalised description.

    A description that normalises to nothing, such as a bare reference number
    or date, would share that empty text with every other one; its group is
    instead the transactions with exactly its text, and `exact` says so.
    """

    key: str
    # In date order.
    transactions: tuple[GoldTransaction, ...]
    # The signed sum in each currency, never added across currencies.
    sums: Mapping[str, Decimal]
    # Each of its accounts' currency, by account ID.
    currencies: Mapping[str, str]
    exact: bool = False
    # How many pairs that look like one transfer hold one of its transactions.
    transfer_pairs: int = 0


def unknown_groups(profile: Profile) -> tuple[UnknownGroup, ...]:
    """Return the current publication's unknowns by group, the most money first.

    A group holding a transfer pair comes before the rest. A group's money is
    its amounts' absolute values added up, in or out alike and across
    currencies; a tie goes to the bigger group, then by text.
    """
    transactions, currencies = published(profile)
    unknown = [t for t in transactions if t.transaction_type == "unknown"]
    grouped: defaultdict[tuple[str, bool], list[GoldTransaction]] = defaultdict(list)
    for transaction in unknown:
        grouped[group_key(transaction.description)].append(transaction)
    pairs = [
        frozenset({out.transaction_id, into.transaction_id})
        for out, into in _transfer_pairs(unknown)
    ]
    groups = [
        replace(
            _group(key, members, currencies, exact=exact),
            transfer_pairs=sum(
                1 for pair in pairs if pair & {t.transaction_id for t in members}
            ),
        )
        for (key, exact), members in grouped.items()
    ]
    return tuple(sorted(groups, key=_order))


type Pair = tuple[GoldTransaction, GoldTransaction]


def transfer_pairs(profile: Profile) -> tuple[tuple[Pair, ...], Mapping[str, str]]:
    """Return the unknowns' same-day transfer pairs, and each account's currency.

    Each pair is its money out, then its money in; by date, then amount.
    """
    transactions, currencies = published(profile)
    unknown = [t for t in transactions if t.transaction_type == "unknown"]
    pairs = sorted(
        _transfer_pairs(unknown),
        key=lambda pair: (pair[0].transaction_date, pair[1].amount),
    )
    return tuple(pairs), currencies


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


# The review kinds of a transaction a claim marks as a transfer, though it
# found no single leg to pair with: it waits for its other leg.
UNPAIRED: Final = frozenset({"unmatched-transfer", "ambiguous-transfer"})


def unpaired_claims(profile: Profile) -> frozenset[str]:
    """Return the transactions marked as transfer but not paired yet.

    Answering them again changes nothing: only the other leg can pair them.
    """
    return frozenset(
        transaction_id
        for item in _review_items(profile)
        if item.kind in UNPAIRED
        for transaction_id in item.transaction_ids
    )


def conflicts(profile: Profile) -> Mapping[str, tuple[str, ...]]:
    """Return the rules that disagree about each transaction a conflict holds."""
    return {
        transaction_id: item.rule_ids
        for item in _review_items(profile)
        if item.kind == "rule-conflict"
        for transaction_id in item.transaction_ids
    }


def _review_items(profile: Profile) -> tuple[ClassificationReviewItem, ...]:
    """Return the current publication's classification review items."""
    with GoldStore(profile, read_only=True) as store:
        reviews = store.classification_reviews()
    if reviews is None:
        raise NothingPublishedError
    return tuple(reviews.items)


def published(
    profile: Profile,
) -> tuple[tuple[GoldTransaction, ...], Mapping[str, str]]:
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
    return tuple(transactions), currencies


def group_key(description: str) -> tuple[str, bool]:
    """Return a description's group text, and whether it is the exact text.

    A normalised text with no letters, such as "" or the "," an amount leaves,
    tells unrelated references apart no better than nothing does.
    """
    normalised = normalise(description)
    if any(character.isalpha() for character in normalised):
        return normalised, False
    return description, True


def _group(
    key: str,
    members: list[GoldTransaction],
    currencies: Mapping[str, str],
    *,
    exact: bool,
) -> UnknownGroup:
    """Build one group: its members in date order and its sum per currency."""
    sums: defaultdict[str, Decimal] = defaultdict(Decimal)
    for member in members:
        sums[currencies[member.account_id]] += member.amount
    ordered = sorted(
        members,
        key=lambda t: (t.transaction_date, t.account_id, t.account_sequence),
    )
    return UnknownGroup(
        key=key,
        transactions=tuple(ordered),
        sums=dict(sums),
        exact=exact,
        currencies={m.account_id: currencies[m.account_id] for m in members},
    )
