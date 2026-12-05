# Copyright 2026 Therkel
"""What `p` does: every same-day transfer pair at once, to tick and accept."""

from collections.abc import Mapping, Sequence
from typing import Final

from budget.profiles import Profile
from budget.sorting.cards import sorted_cards
from budget.sorting.colour import heading, key, keys
from budget.sorting.disclosure import impact_lines
from budget.sorting.draft import SORTED_CHANGES, saved_as_shown
from budget.sorting.grouping import Pair, transfer_pairs, unknown_groups
from budget.sorting.impact import assess
from budget.sorting.reports import say
from budget.sorting.saving import Replacements
from budget.sorting.writing import transfer_rules

_HEADING: Final = "TRANSFER PAIRS"
_NAVIGATION: Final = (
    "Type a number to tick or untick it; [a] accept the ticked; [b] back"
)
_SAVE: Final = "[y] save  [b] back"


def accept_pairs(profile: Profile) -> None:
    """List every pair, ticked; a number unticks or reticks one.

    `a` shows what transfer rules for the ticked pairs' texts would change,
    and `y` saves them; `b` goes back writing nothing.
    """
    pairs, currencies = transfer_pairs(profile)
    ticked = [True] * len(pairs)
    while True:
        _list(pairs, ticked, currencies)
        typed = _typed(len(pairs))
        if typed == "b":
            return
        if typed == "a":
            chosen = [pair for pair, tick in zip(pairs, ticked, strict=True) if tick]
            if not chosen:
                say("No pair is ticked.")
            elif _accepted(profile, chosen):
                return
            continue
        index = int(typed) - 1
        ticked[index] = not ticked[index]


def _accepted(profile: Profile, chosen: Sequence[Pair]) -> bool:
    """Show the transfer rules' impact and save them on `y`; say if saved."""
    legs = {t.transaction_id for pair in chosen for t in pair}
    groups = [
        group
        for group in unknown_groups(profile)
        if legs & {t.transaction_id for t in group.transactions}
    ]

    def writes() -> Replacements:
        """Read the rules and return them with a transfer rule for each group."""
        return transfer_rules(profile, groups)

    impact = assess(profile, writes())
    if impact is None:
        say("The input files do not load: run budget check to see why.")
        return False
    say("")
    say(heading("WHAT WOULD CHANGE"))
    for line in impact_lines(impact):
        say(line)
    say("")
    say(heading(SORTED_CHANGES))
    # Every one is shown: the pairs have no inspect action to page them.
    for line in sorted_cards(impact, shown=len(impact.of_sorted), more=""):
        say(line)
    say(keys(_SAVE))
    while (typed := input("Save: ").strip().lower()) not in {"y", "b"}:
        say("Enter y or b.")
    return typed == "y" and saved_as_shown(profile, impact, writes)


def _typed(count: int) -> str:
    """Ask until the answer is a pair's number, `a` or `b`."""
    while True:
        typed = input("Pairs: ").strip().lower()
        if typed in {"a", "b"} or (typed.isdecimal() and 1 <= int(typed) <= count):
            return typed
        say(f"Enter 1-{count}, a or b.")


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
