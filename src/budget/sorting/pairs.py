# Copyright 2026 Therkel
"""Select connected transfer pairs and save their rules in one publication."""

from functools import partial

from budget.profiles import Profile
from budget.sorting.cards import confirm, preview
from budget.sorting.draft import StalePreviewError, commit_preview
from budget.sorting.grouping import Pair, Queue, group_key, queue
from budget.sorting.impact import Impact, assess
from budget.sorting.menus import ask, heading, key, keys
from budget.sorting.reports import say
from budget.sorting.saving import Saved
from budget.sorting.writing import condition, group_text, replacements


def _connected(pairs: list[Pair], index: int) -> set[int]:
    """Toggling a text toggles all pairs reachable through either leg."""
    texts = [{group_key(t) for t in pair} for pair in pairs]
    reached = texts[index].copy()
    while True:
        linked = {i for i, keys in enumerate(texts) if keys & reached}
        expanded = set().union(*(texts[i] for i in linked))
        if expanded == reached:
            return linked
        reached = expanded


def accept_pairs(profile: Profile, view: Queue) -> Saved | None:
    """Keep the selection while browsing. Refresh it if the publication changed."""
    selected = set(range(len(view.pairs)))
    while view.pairs:
        if not _select(view, selected):
            return None
        legs = {t.transaction_id for i in selected for t in view.pairs[i]}
        rules = [(g, [condition(group_text(g))]) for g in view.groups if g.ids & legs]
        writes = partial(replacements, profile, rules)
        impact = assess(profile, writes())
        if not _approved(impact, legs):
            continue
        try:
            return commit_preview(profile, impact, writes)
        except StalePreviewError:
            say(
                "What these rules change has changed since they were shown: "
                "nothing was written. Here are the pairs again."
            )
            view = queue(profile)
            selected = set(range(len(view.pairs)))
    say("No transfer pair waits.")
    return None


def _list(view: Queue, selected: set[int]) -> None:
    currencies = view.groups[0].currencies
    say("", heading("TRANSFER PAIRS"))
    for number, (out, into) in enumerate(view.pairs, 1):
        mark = "[x]" if number - 1 in selected else "[ ]"
        say(
            f"{key(str(number))} {mark} {out.transaction_date}  "
            f"{into.amount} {currencies[into.account_id]}  "
            f'{out.account_id} "{out.description}" '
            f'-> {into.account_id} "{into.description}"'
        )
    say(
        "Pairs that share a text tick together: one rule covers the text.",
        keys("Type a number to tick or untick it; [a] accept the ticked; [b] back"),
    )


def _approved(impact: Impact | None, legs: set[str]) -> bool:
    if impact is None:
        say("The input files do not load: run budget check to see why.")
        return False
    if all(impact.after[leg].transaction_type == "unknown" for leg in legs):
        say(
            "CANNOT APPLY: the rules would sort none of the ticked pairs: "
            "other rules hold them."
        )
        return False
    preview(impact, legs, pairs=True)
    return confirm(impact, legs, pairs=True) == "y"


def _select(view: Queue, selected: set[int]) -> bool:
    while True:
        _list(view, selected)
        typed = ask("Pairs: ", len(view.pairs), "ab")
        if typed == "b":
            return False
        if typed.isdecimal():
            selected ^= _connected(view.pairs, int(typed) - 1)
        elif selected:
            return True
        else:
            say("No pair is ticked.")
