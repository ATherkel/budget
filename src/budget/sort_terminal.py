# Copyright 2026 Therkel
"""`budget sort` at a terminal: show each group and read the person's answer."""

import sys

from budget.profiles import Profile
from budget.prompting import a_terminal_is_available
from budget.sorting import Group, groups

# How many of a group's transactions it shows before the question.
EXAMPLES = 3


def heading(group: Group, number: int, total: int) -> str:
    """Return the lines that open a group: its name, count and sums."""
    return (
        f"Group {number} of {total}: {group.name}\n"
        f"  {len(group.transactions)} transactions, "
        f"{group.money_out:.2f} {group.currency} out, "
        f"{group.money_in:.2f} {group.currency} in\n"
    )


def examples(group: Group) -> str:
    """Return a line for each of the group's three newest transactions."""
    newest = sorted(group.transactions, key=lambda t: t.transaction_date, reverse=True)
    return "".join(
        f"    {t.transaction_date:%d-%m-%Y}  {t.account_id}  "
        f"{t.amount:.2f} {t.currency}  {t.description}\n"
        for t in newest[:EXAMPLES]
    )


class SortNeedsTerminalError(RuntimeError):
    """`budget sort` was started with nobody at a terminal to answer it."""

    def __init__(self) -> None:
        """Say where to run it."""
        super().__init__("budget sort asks questions, so run it at a terminal")


def run(profile: Profile) -> None:
    """Show the groups one at a time until the person quits."""
    if not a_terminal_is_available():
        raise SortNeedsTerminalError
    found = groups(profile)
    for number, group in enumerate(found, start=1):
        sys.stdout.write("\n" + heading(group, number, len(found)) + examples(group))
        if input("[s] skip  [q] quit: ").strip().casefold() == "q":
            return
    sys.stdout.write("\nNo groups are left to sort.\n")
