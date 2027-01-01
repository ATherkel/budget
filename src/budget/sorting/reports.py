# Copyright 2026 Therkel
"""What `sort` prints about the publication: the progress line and month table."""

import sys
from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal
from typing import Final

from budget.profiles import Profile
from budget.sorting.grouping import published

INDENT: Final = "  "


def say(*lines: str) -> None:
    """Write lines to the terminal."""
    sys.stdout.write("\n".join(lines) + "\n")


def amounts(rows: Iterable[tuple[str, Decimal]]) -> str:
    """Keep incoming and outgoing amounts separate for each currency."""
    sides: defaultdict[tuple[str, bool], Decimal] = defaultdict(lambda: Decimal("0.00"))
    for currency, amount in rows:
        sides[currency, amount > 0] += amount
    return ", ".join(
        f"in {sides[c, True]} {c}, out {sides[c, False]} {c}"
        for c in sorted({c for c, _ in sides})
    )


def progress(profile: Profile) -> str:
    """Say how much of the publication is sorted, and the unknown money left.

    Unknown money in and out are summed apart in each currency, never netted,
    so a month of both does not look settled.
    """
    transactions, currencies, _ = published(profile)
    unknown = [t for t in transactions if t.transaction_type == "unknown"]
    sides = amounts((currencies[t.account_id], t.amount) for t in unknown)
    total = len(transactions)
    sorted_count = total - len(unknown)
    percent = round(100 * sorted_count / total) if total else 100
    left = f"{len(unknown)} unknown left" + (f": {sides}" if sides else "")
    return f"Sorted {sorted_count} of {total} ({percent}%), {left}"


# Each money column of the month table, and the kinds it adds up. Unknown is
# split by sign, so money in and out never net to a settled-looking month.
def month_table(profile: Profile) -> tuple[str, ...]:
    """Summarise the current publication by month and currency."""
    transactions, currencies, _ = published(profile)
    sums: defaultdict[tuple[str, str], defaultdict[str, Decimal]] = defaultdict(
        lambda: defaultdict(lambda: Decimal("0.00"))
    )
    for t in transactions:
        kind = t.transaction_type
        if kind == "unknown":
            kind = "unknown in" if t.amount > 0 else "unknown out"
        sums[t.transaction_date.strftime("%Y-%m"), currencies[t.account_id]][kind] += (
            t.amount
        )
    rows = [["Month", "Currency", "In", "Out", "Transfer", "Unknown in", "Unknown out"]]
    for (month, currency), row in sorted(sums.items()):
        rows.append(
            [
                month,
                currency,
                str(row["income"]),
                str(row["expense"] + row["refund"]),
                str(row["transfer"]),
                str(row["unknown in"]),
                str(row["unknown out"]),
            ]
        )
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    align = [str.ljust, str.ljust, *([str.rjust] * 5)]
    return tuple(
        "  ".join(
            fmt(cell, width)
            for fmt, cell, width in zip(align, row, widths, strict=True)
        )
        for row in rows
    )
