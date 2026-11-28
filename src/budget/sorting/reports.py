# Copyright 2026 Therkel
"""What `sort` prints about the publication: the progress line and month table."""

import sys
from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal
from typing import Final

from budget.gold.models import GoldTransaction
from budget.profiles import Profile
from budget.sorting.grouping import published

INDENT: Final = "  "


def say(line: str) -> None:
    """Write one line of the conversation."""
    sys.stdout.write(f"{line}\n")


def progress(profile: Profile) -> str:
    """Say how much of the publication is sorted, and the unknown money left.

    Unknown money in and out are summed apart in each currency, never netted,
    so a month of both does not look settled.
    """
    transactions, currencies = published(profile)
    unknown = [t for t in transactions if t.transaction_type == "unknown"]
    money_in: defaultdict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    money_out: defaultdict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for transaction in unknown:
        side = money_in if transaction.amount > 0 else money_out
        side[currencies[transaction.account_id]] += transaction.amount
    sides = ", ".join(
        f"in {money_in[currency]} {currency}, out {money_out[currency]} {currency}"
        for currency in sorted({*money_in, *money_out})
    )
    total = len(transactions)
    sorted_count = total - len(unknown)
    percent = round(100 * sorted_count / total) if total else 100
    left = f"{len(unknown)} unknown left" + (f": {sides}" if sides else "")
    return f"Sorted {sorted_count} of {total} ({percent}%), {left}"


# Each money column of the month table, and the kinds it adds up. Unknown is
# split by sign, so money in and out never net to a settled-looking month.
_COLUMNS: Final = (
    ("In", frozenset({"income"})),
    ("Out", frozenset({"expense", "refund"})),
    ("Transfer", frozenset({"transfer"})),
    ("Unknown in", frozenset({"unknown in"})),
    ("Unknown out", frozenset({"unknown out"})),
)


def _kind(transaction: GoldTransaction) -> str:
    """Name the column kind of a transaction: its type, or unknown in or out."""
    if transaction.transaction_type != "unknown":
        return transaction.transaction_type
    return "unknown in" if transaction.amount > 0 else "unknown out"


def month_table(profile: Profile) -> tuple[str, ...]:
    """Return the month table: a header, then one row per month and currency.

    Month and currency are aligned left, every amount right.
    """
    transactions, currencies = published(profile)
    sums: defaultdict[tuple[str, str], defaultdict[str, Decimal]] = defaultdict(
        lambda: defaultdict(lambda: Decimal("0.00"))
    )
    for transaction in transactions:
        month = transaction.transaction_date.strftime("%Y-%m")
        row = (month, currencies[transaction.account_id])
        sums[row][_kind(transaction)] += transaction.amount
    rows = [
        [month, currency]
        + [str(sum(by_kind[kind] for kind in kinds)) for _, kinds in _COLUMNS]
        for (month, currency), by_kind in sorted(sums.items())
    ]
    header = ["Month", "Currency", *(name for name, _ in _COLUMNS)]
    widths = [max(len(row[i]) for row in [header, *rows]) for i in range(len(header))]

    def line(cells: Sequence[str]) -> str:
        left = [
            cell.ljust(width) for cell, width in zip(cells[:2], widths[:2], strict=True)
        ]
        right = [
            cell.rjust(width) for cell, width in zip(cells[2:], widths[2:], strict=True)
        ]
        return "  ".join([*left, *right])

    return tuple(line(cells) for cells in [header, *rows])
