# Copyright 2026 Therkel
"""What `p` does: every same-day transfer pair at once, to tick and accept."""

from collections.abc import Mapping, Sequence
from typing import Final

from budget.profiles import Profile
from budget.sorting.colour import heading, key, keys
from budget.sorting.grouping import Pair, transfer_pairs
from budget.sorting.reports import say

_HEADING: Final = "TRANSFER PAIRS"
_NAVIGATION: Final = (
    "Type a number to tick or untick it; [a] accept the ticked; [b] back"
)


def accept_pairs(profile: Profile) -> None:
    """List every pair, ticked; a number unticks or reticks one, until `b`."""
    pairs, currencies = transfer_pairs(profile)
    ticked = [True] * len(pairs)
    while True:
        _list(pairs, ticked, currencies)
        typed = _typed(len(pairs))
        if typed == "b":
            return
        index = int(typed) - 1
        ticked[index] = not ticked[index]


def _typed(count: int) -> str:
    """Ask until the answer is a pair's number or `b`."""
    while True:
        typed = input("Pairs: ").strip().lower()
        if typed == "b" or (typed.isdecimal() and 1 <= int(typed) <= count):
            return typed
        say(f"Enter 1-{count} or b.")


def _list(
    pairs: Sequence[Pair], ticked: Sequence[bool], currencies: Mapping[str, str]
) -> None:
    """Show each pair with its tick, then how to answer."""
    say("")
    say(heading(_HEADING))
    for number, ((out, into), tick) in enumerate(zip(pairs, ticked, strict=True), 1):
        mark = "[x]" if tick else "[ ]"
        say(
            f"{key(str(number))} {mark} {out.transaction_date}  "
            f"{into.amount} {currencies[into.account_id]}  "
            f'{out.account_id} "{out.description}" '
            f'→ {into.account_id} "{into.description}"'
        )
    say(keys(_NAVIGATION))
