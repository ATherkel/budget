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
from budget.inputs import load_configuration
from budget.inputs.rules import ClaimTransfer
from budget.profiles import Profile

# Words a bank adds around a shop's name to say how it was paid, folded.
PAYMENT_WORDS = frozenset({"dankort-nota", "dankort", "visa", "mobilepay", "nota"})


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
    """Every transaction the current publication leaves unknown, and asks about.

    One a transfer claim covers is waiting for its pair, so it is left out.
    """
    claims = {
        rule.rule_id
        for rule in load_configuration(profile).rules.values()
        if isinstance(rule.then, ClaimTransfer)
    }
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
        and not claims.intersection(t.classification.rule_ids)
    )


def money_out_sorted(profile: Profile) -> int:
    """Return the whole percent of money out the publication sorts, rounded down.

    Rounding down keeps 100% for when nothing is left: one unknown krone in
    a thousand still shows 99%.
    """
    with GoldStore(profile, read_only=True) as store:
        publication = store.current()
        if publication is None:
            raise NothingPublishedError
        published = store.open(publication.publication_id).transactions(
            start_date=date.min, end_date=date.max, account_ids=None
        )
    out = [t for t in published if t.amount < 0]
    total = -sum((t.amount for t in out), Decimal(0))
    if not total:
        return 100
    unsorted = -sum(
        (t.amount for t in out if t.transaction_type == "unknown"), Decimal(0)
    )
    return int((total - unsorted) * 100 // total)


def unsure_rule_ids(profile: Profile) -> frozenset[str]:
    """Return the IDs of the rules saved as "not sure".

    The mark is read from `rules.toml`, so confirming a rule shows at once.
    """
    rules = load_configuration(profile).rules.values()
    return frozenset(rule.rule_id for rule in rules if rule.unsure)


def unsure_share(profile: Profile) -> int:
    """Return the whole percent of sorted money out that unsure rules sort."""
    unsure = unsure_rule_ids(profile)
    with GoldStore(profile, read_only=True) as store:
        publication = store.current()
        if publication is None:
            raise NothingPublishedError
        published = store.open(publication.publication_id).transactions(
            start_date=date.min, end_date=date.max, account_ids=None
        )
    out = [t for t in published if t.amount < 0 and t.transaction_type != "unknown"]
    total = -sum((t.amount for t in out), Decimal(0))
    if not total:
        return 0
    marked = -sum(
        (t.amount for t in out if unsure.intersection(t.classification.rule_ids)),
        Decimal(0),
    )
    return int(marked * 100 // total)


def progress(profile: Profile) -> str:
    """Say how much money out is sorted, and how much of that is unsure."""
    unsure = unsure_share(profile)
    apart = f", {unsure}% of it unsure" if unsure else ""
    return f"{money_out_sorted(profile)}% of money out is sorted{apart}."


def unsure_progress(profile: Profile) -> str | None:
    """Return the progress line when any answer is unsure, else `None`.

    A household that never saves "not sure" sees no new line.
    """
    return progress(profile) if unsure_rule_ids(profile) else None


def shop_name(description: str) -> str:
    """Return the shop a description names, without payment words or numbers.

    A word holding a digit is a terminal number, a card number or a date, so
    it is dropped too. A description with nothing else left keeps its text.
    """
    kept = [
        word
        for word in description.split()
        if not any(character.isdigit() for character in word)
        and word.casefold().strip(".,:;") not in PAYMENT_WORDS
    ]
    return " ".join(kept) or description.strip()


@dataclass(frozen=True)
class Pair:
    """Two unknowns that look like one transfer: same day, opposite amounts."""

    out: SortTransaction
    into: SortTransaction


def transfer_pairs(profile: Profile) -> tuple[Pair, ...]:
    """Pair each unknown money out with an unknown money in, oldest first.

    The money in must be on the same day, of the same amount, in another
    account, and not paired already.
    """
    unknown = unknown_transactions(profile)
    outs = sorted(
        (t for t in unknown if t.amount < 0),
        key=lambda t: (t.transaction_date, t.transaction_id),
    )
    paired: set[str] = set()
    found: list[Pair] = []
    for out in outs:
        into = next(
            (
                t
                for t in unknown
                if t.transaction_id not in paired
                and t.amount == -out.amount
                and t.transaction_date == out.transaction_date
                and t.account_id != out.account_id
            ),
            None,
        )
        if into is not None:
            paired.add(into.transaction_id)
            found.append(Pair(out, into))
    return tuple(found)


def groups(profile: Profile) -> tuple[Group, ...]:
    """Group the unknown transactions by shop, the most money out first.

    A group is named by its newest transaction's shop name.
    """
    by_shop: dict[str, list[SortTransaction]] = {}
    for transaction in unknown_transactions(profile):
        key = shop_name(transaction.description).casefold()
        by_shop.setdefault(key, []).append(transaction)
    found = [
        Group(
            shop_name(max(members, key=lambda t: t.transaction_date).description),
            tuple(members),
        )
        for members in by_shop.values()
    ]
    return tuple(
        sorted(found, key=lambda g: (-g.money_out, -len(g.transactions), g.name))
    )
