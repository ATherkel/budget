# Copyright 2026 Therkel
"""An answer as a draft: its future matching criteria, its impact and next actions.

Nothing is written until Save is chosen; `writing` makes the files' new text
and `saving` writes it under the lock.
"""

from collections.abc import Callable, Mapping
from typing import Final

from budget.profiles import Profile
from budget.sorting.disclosure import (
    change_line,
    impact_lines,
    ineffective_reason,
    sorted_lines,
)
from budget.sorting.grouping import UnknownGroup
from budget.sorting.impact import Impact, assess
from budget.sorting.reports import INDENT, say
from budget.sorting.saving import Replacements, save
from budget.sorting.writing import NewCategory, ask_new_category, replacements

# The question an answer that changes sorted transactions asks before saving.
_CONFIRM: Final = "[y] save  [l] list every change  [n] cancel: "
# The draft's next actions, numbered so the actions that edit it come first.
_SAVE: Final = "7"
_CANCEL: Final = "8"
# A rule's priority when it names none, as `rules.toml` reads it.
_PRIORITY: Final = 0


def classify(profile: Profile, group: UnknownGroup, answer: str) -> None:
    """Ask what `n` needs, then show the draft and save it if Save is chosen."""
    new = ask_new_category(profile, group) if answer == "n" else None

    def writes() -> Replacements:
        """Read the files and return the draft's new text for them."""
        return replacements(profile, group, answer, new)

    while True:
        impact = assess(profile, writes())
        names = {} if impact is None else impact.names
        for line in _criteria(group, _outcome(answer, new, names)):
            say(line)
        if impact is None:
            say("Not measured: the input files do not load. Save shows why.")
        if not (
            _saving(applicable=True) if impact is None else _confirmed(impact, group)
        ):
            say("Nothing was written.")
            say("")
            return
        if _saved_as_shown(profile, impact, writes):
            return


def _saved_as_shown(
    profile: Profile, impact: Impact | None, writes: Callable[[], Replacements]
) -> bool:
    """Save the draft under the lock; say `False` if its impact had changed."""
    unchanged = True

    def confirmed() -> Replacements | None:
        """Make the files' new text under the lock, if its impact is the one shown."""
        nonlocal unchanged
        made = writes()
        # Compared even with no impact shown: files that did not load then
        # may load now, with an impact nobody saw.
        if assess(profile, made) != impact:
            say(
                "What this draft changes has changed since it was shown: nothing "
                "was written. Here is the draft again."
            )
            unchanged = False
            return None
        return made

    save(profile, confirmed)
    return unchanged


def _matched(group: UnknownGroup) -> str:
    """Say which descriptions the group's rule matches, from the group's own text."""
    if group.exact:
        return f'description is exactly "{group.key}"'
    return f'normalised description is "{group.key}"'


def _outcome(answer: str, new: NewCategory | None, names: Mapping[str, str]) -> str:
    """Name the draft's outcome: its category by name, or a transfer claim."""
    if answer == "t":
        return "Transfer claim (paired only when its other leg is found)"
    return f"Category: {new.name if new is not None else names.get(answer, answer)}"


def _criteria(group: UnknownGroup, outcome: str) -> tuple[str, ...]:
    """Say what the draft's rule will match in future, and what it makes them."""
    text = "exact" if group.exact else "normalised"
    return (
        "",
        "FUTURE MATCHING CRITERIA",
        f'{INDENT}Text: [default] {text} "{group.key}"',
        f"{INDENT}Account: [default] any account",
        f"{INDENT}Direction: [default] both directions",
        f"{INDENT}Outcome: [chosen] {outcome}",
        f"{INDENT}Priority: [default] {_PRIORITY}",
        "",
        "WHAT WOULD CHANGE",
    )


def _confirmed(impact: Impact, group: UnknownGroup) -> bool:
    """Show the draft's impact; after Save, ask once more if it changes sorted ones.

    `l` lists every change and asks again; anything but `y` or `l` declines,
    so an answer never re-sorts by default.
    """
    for line in impact_lines(impact, _matched(group)):
        say(line)
    if impact.of_sorted:
        for line in sorted_lines(impact):
            say(line)
    members = {t.transaction_id for t in group.transactions}
    problem = None
    if not impact.answers(members):
        problem = ineffective_reason(impact, group.transactions[0].transaction_id)
        say("")
        say(
            f"CANNOT APPLY: {problem} Cancel the draft, then skip the group with "
            "s or change those rules in rules.toml."
        )
    if not _saving(applicable=problem is None):
        return False
    if not impact.of_sorted:
        return True
    while (typed := input(_CONFIRM).strip().lower()) == "l":
        say("Every change:")
        for change in impact.changes:
            say(change_line(change, impact))
    return typed == "y"


def _saving(*, applicable: bool) -> bool:
    """Offer the draft's next actions until one is chosen; say whether it is Save.

    Save on a draft that cannot apply writes nothing and asks again.
    """
    say("")
    say("NEXT ACTIONS")
    say(f"[{_SAVE}] Save")
    say(f"[{_CANCEL}] Cancel draft")
    while (typed := input("Action: ").strip()) != _CANCEL:
        if typed == _SAVE and applicable:
            return True
        if typed == _SAVE:
            say("This draft cannot apply.")
        else:
            say(f"Enter {_SAVE} or {_CANCEL}.")
    return False
