# Copyright 2026 Therkel
"""`budget sort` at a terminal: show each group and read the person's answer."""

import sys

from budget.profiles import Profile
from budget.sorting import Group, groups


def heading(group: Group, number: int, total: int) -> str:
    """Return the lines that open a group: its name, count and sums."""
    return (
        f"Group {number} of {total}: {group.name}\n"
        f"  {len(group.transactions)} transactions, "
        f"{group.money_out:.2f} {group.currency} out, "
        f"{group.money_in:.2f} {group.currency} in\n"
    )


def run(profile: Profile) -> None:
    """Show the groups one at a time until the person quits."""
    found = groups(profile)
    for number, group in enumerate(found, start=1):
        sys.stdout.write(heading(group, number, len(found)))
        if input("[q] quit: ").strip().casefold() == "q":
            return
