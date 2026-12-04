# Copyright 2026 Therkel
"""One answer: ask what it needs, show its impact, confirm it, save it.

The person is asked everything first, with no lock held; the files are read
and their new text made only once `saving` holds the writer lock.
"""

from typing import Final

from budget.profiles import Profile
from budget.sorting.disclosure import (
    change_line,
    impact_lines,
    ineffective_lines,
    sorted_lines,
)
from budget.sorting.grouping import UnknownGroup
from budget.sorting.impact import Impact, assess
from budget.sorting.reports import INDENT, say
from budget.sorting.saving import Replacements, save
from budget.sorting.writing import (
    NewCategory,
    holds_group,
    offered_direction,
    replacements,
)

# The question an answer that changes sorted transactions asks before saving.
_CONFIRM: Final = "[y] save  [l] list every change  [n] cancel: "


def classify(profile: Profile, group: UnknownGroup, answer: str) -> None:
    """Ask what `n` needs, then save a category, `t` or `n` as the files' new text."""
    new = _ask_new_category(profile, group) if answer == "n" else None
    impact = assess(profile, replacements(profile, group, answer, new))
    members = [t.transaction_id for t in group.transactions]
    if impact is not None and not impact.answers(members):
        for line in ineffective_lines(impact, members):
            say(line)
        say("")
        return
    if impact is not None and not _confirmed(impact, _matched(group)):
        say("Nothing was written.")
        say("")
        return

    def confirmed() -> Replacements | None:
        """Make the files' new text under the lock, if its impact is the one shown."""
        writes = replacements(profile, group, answer, new)
        # Compared even with no impact shown: files that did not load then
        # may load now, with an impact nobody saw.
        if assess(profile, writes) != impact:
            say(
                "What this answer changes has changed since it was shown: nothing "
                "was written, and it is asked again."
            )
            say("")
            return None
        return writes

    save(profile, confirmed)


def _matched(group: UnknownGroup) -> str:
    """Say which descriptions the group's rule matches, from the group's own text."""
    if group.exact:
        return f'description is exactly "{group.key}"'
    return f'normalised description is "{group.key}"'


def _confirmed(impact: Impact, matched: str) -> bool:
    """Show the impact; ask only when it changes transactions already sorted.

    `l` lists every change and asks again; anything but `y` or `l` declines,
    so an answer never re-sorts by default.
    """
    for line in impact_lines(impact, matched):
        say(line)
    if not impact.of_sorted:
        return True
    for line in sorted_lines(impact):
        say(line)
    while (typed := input(_CONFIRM).strip().lower()) == "l":
        say("Every change:")
        for change in impact.changes:
            say(change_line(change, impact))
    return typed == "y"


def _ask_new_category(profile: Profile, group: UnknownGroup) -> NewCategory:
    """Ask a new category's name and group, and a new group's direction.

    The taxonomy is read only to know whether the group is new; the answer is
    applied to the taxonomy read again under the lock.
    """
    name = input(f"{INDENT}name: ").strip()
    group_answer = input(f"{INDENT}group: ").strip()
    direction = None
    if not holds_group(profile, group_answer):
        offered = offered_direction(group)
        direction = input(f"{INDENT}direction [{offered}]: ").strip() or offered
    return NewCategory(name, group_answer, direction)
