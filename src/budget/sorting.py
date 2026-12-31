# Copyright 2026 Therkel
"""Group the unknown transactions of the current publication for sorting.

This module knows nothing of a terminal: the command line and any other front
end ask it for the groups and show them their own way.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from budget.analytics import NothingPublishedError
from budget.gold.store import GoldStore
from budget.profiles import Profile


@dataclass(frozen=True)
class SortTransaction:
    """One unknown transaction as a group shows it."""

    transaction_id: str
    account_id: str
    transaction_date: date
    amount: Decimal
    currency: str
    description: str


@dataclass(frozen=True)
class Group:
    """The unknown transactions of one shop."""

    name: str
    transactions: tuple[SortTransaction, ...]

    @property
    def money_out(self) -> Decimal:
        """The group's outflows, as a positive amount."""
        return -sum((t.amount for t in self.transactions if t.amount < 0), Decimal(0))

    @property
    def money_in(self) -> Decimal:
        """The group's inflows."""
        return sum((t.amount for t in self.transactions if t.amount > 0), Decimal(0))

    @property
    def currency(self) -> str:
        """The currency the group's sums are in."""
        return self.transactions[0].currency


def unknown_transactions(profile: Profile) -> tuple[SortTransaction, ...]:
    """Every transaction the current publication leaves unknown."""
    if not profile.gold_store.exists():
        raise NothingPublishedError
    with GoldStore(profile, read_only=True) as store:
        publication = store.current()
        if publication is None:
            raise NothingPublishedError
        gold = store.open(publication.publication_id)
        currencies = {
            account.account_id: account.currency for account in gold.accounts()
        }
        published = gold.transactions(
            start_date=date.min, end_date=date.max, account_ids=None
        )
    return tuple(
        SortTransaction(
            transaction_id=t.transaction_id,
            account_id=t.account_id,
            transaction_date=t.transaction_date,
            amount=t.amount,
            currency=currencies[t.account_id],
            description=t.description,
        )
        for t in published
        if t.transaction_type == "unknown"
    )


def groups(profile: Profile) -> tuple[Group, ...]:
    """Group the unknown transactions by shop, the most money out first."""
    by_name: dict[str, list[SortTransaction]] = {}
    for transaction in unknown_transactions(profile):
        by_name.setdefault(transaction.description, []).append(transaction)
    found = [Group(name, tuple(members)) for name, members in by_name.items()]
    return tuple(
        sorted(found, key=lambda g: (-g.money_out, -len(g.transactions), g.name))
    )
