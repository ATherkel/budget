# Copyright 2026 Therkel
"""What `p` does: every same-day transfer pair at once, to tick and accept."""

from collections.abc import Mapping, Sequence
from typing import Final, Literal

from budget.profiles import Profile
from budget.sorting.cards import sorted_cards
from budget.sorting.colour import heading, key, keys
from budget.sorting.disclosure import impact_lines
from budget.sorting.draft import SORTED_CHANGES, saved_as_shown
from budget.sorting.grouping import (
    Pair,
    UnknownGroup,
    transfer_pairs,
    unknown_groups,
)
from budget.sorting.impact import assess
from budget.sorting.reports import say
from budget.sorting.saving import Replacements
from budget.sorting.writing import transfer_rules

_HEADING: Final = "TRANSFER PAIRS"
_TOGETHER: Final = "Pairs that share a text tick together: one rule covers the text."
_NAVIGATION: Final = (
    "Type a number to tick or untick it; [a] accept the ticked; [b] back"
)
_SAVE: Final = "[y] save  [b] back"
_STALE: Final = (
    "What these rules change has changed since they were shown: nothing was "
    "written. Here are the pairs again."
)

# What an accept came to: saved, not saved as its impact changed, or kept
# on the list (refused, or `b` at the save).
type _Accept = Literal["saved", "stale", "kept"]


def accept_pairs(profile: Profile) -> None:
    """List every pair, ticked; a number unticks or reticks one.

    `a` shows what transfer rules for the ticked pairs' texts would change,
    and `y` saves them; `b` goes back writing nothing.
    """
    while True:
        pairs, currencies = transfer_pairs(profile)
        if not pairs:
            say("No transfer pair waits.")
            return
        # A save whose impact changed meanwhile reads the pairs again.
        if not _tick_and_accept(profile, pairs, currencies):
            return


def _tick_and_accept(
    profile: Profile, pairs: Sequence[Pair], currencies: Mapping[str, str]
) -> bool:
    """Loop over the list until saved or `b`; say `True` to read it again."""
    together = _sharing_a_text(pairs, unknown_groups(profile))
    ticked = [True] * len(pairs)
    while True:
        _list(pairs, ticked, currencies)
        typed = _typed(len(pairs))
        if typed == "b":
            return False
        if typed == "a":
            chosen = [pair for pair, tick in zip(pairs, ticked, strict=True) if tick]
            if not chosen:
                say("No pair is ticked.")
            elif (outcome := _accepted(profile, chosen)) != "kept":
                return outcome == "stale"
            continue
        index = int(typed) - 1
        tick = not ticked[index]
        for each in together[index]:
            ticked[each] = tick


def _sharing_a_text(
    pairs: Sequence[Pair], groups: Sequence[UnknownGroup]
) -> tuple[frozenset[int], ...]:
    """Return, for each pair, the pairs it ticks with: those sharing a text.

    A rule covers a group's whole text, so a pair cannot be left unknown while
    another of its text is sorted; sharing is followed from pair to pair.
    """
    text_of = {t.transaction_id: g.key for g in groups for t in g.transactions}
    texts = [{text_of[t.transaction_id] for t in pair} for pair in pairs]
    together: list[frozenset[int]] = []
    for start in range(len(pairs)):
        found = {start}
        reached = set(texts[start])
        grew = True
        while grew:
            more = {i for i, text in enumerate(texts) if text & reached} - found
            grew = bool(more)
            found |= more
            for i in more:
                reached |= texts[i]
        together.append(frozenset(found))
    return tuple(together)


def _accepted(profile: Profile, chosen: Sequence[Pair]) -> _Accept:
    """Show the transfer rules' impact and save them on `y`; say how it went."""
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
        return "kept"
    if all(impact.after[leg].transaction_type == "unknown" for leg in legs):
        say(
            "CANNOT APPLY: the rules would sort none of the ticked pairs: "
            "other rules hold them."
        )
        return "kept"
    say("")
    say(heading("WHAT WOULD CHANGE"))
    for line in impact_lines(impact):
        say(line)
    inside = len(impact.matched & legs)
    total = len(impact.matched)
    say(
        f"Direct matches: the rules would match {total} transactions directly: "
        f"{inside} in the ticked pairs and {total - inside} elsewhere."
    )
    say("")
    say(heading(SORTED_CHANGES))
    # Every one is shown: the pairs have no inspect action to page them.
    for line in sorted_cards(impact, shown=len(impact.of_sorted), more=""):
        say(line)
    say(keys(_SAVE))
    while (typed := input("Save: ").strip().lower()) not in {"y", "b"}:
        say("Enter y or b.")
    if typed == "b":
        return "kept"
    return "saved" if saved_as_shown(profile, impact, writes, stale=_STALE) else "stale"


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
            f'-> {into.account_id} "{into.description}"'
        )
    say(_TOGETHER)
    say(keys(_NAVIGATION))
