# Copyright 2026 Therkel
"""Turn an answer into rules and categories: the files' new text, then saved.

The person is asked everything first, with no lock held; the files are read
and their new text made only once `saving` holds the writer lock.
"""

import re
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from budget.inputs.rules import fold
from budget.profiles import RULES_FILE_NAME, TAXONOMY_FILE_NAME, Profile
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
from budget.sorting.suggestion import table_name
from budget.suggesting import slug, toml_string, unique_id

# The question an answer that changes sorted transactions asks before saving.
_CONFIRM: Final = "[y] save  [l] list every change  [n] cancel: "
# A draft's next actions, numbered as the prototype numbers them.
_SAVE: Final = "7"
_CANCEL: Final = "8"
# A rule's priority when it names none, as `rules.toml` reads it.
_PRIORITY: Final = 0


@dataclass(frozen=True)
class NewCategory:
    """What `n` asks: the category's name and its group's ID or name.

    `direction` is asked only for a group the taxonomy did not hold when asked.
    """

    name: str
    group: str
    direction: str | None


def classify(profile: Profile, group: UnknownGroup, answer: str) -> None:
    """Ask what `n` needs, then save a category, `t` or `n` as the files' new text."""
    new = _ask_new_category(profile, group) if answer == "n" else None

    def writes() -> Replacements:
        """Read the files and return the draft's new text for them."""
        return _replacements(profile, group, answer, new)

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
        if not _stale_on_save(profile, impact, writes):
            return


def _stale_on_save(
    profile: Profile, impact: Impact | None, writes: Callable[[], Replacements]
) -> bool:
    """Save the draft under the lock unless its impact changed; say if it had."""
    stale: list[bool] = []

    def confirmed() -> Replacements | None:
        """Make the files' new text under the lock, if its impact is the one shown."""
        made = writes()
        # Compared even with no impact shown: files that did not load then
        # may load now, with an impact nobody saw.
        if assess(profile, made) != impact:
            say(
                "What this draft changes has changed since it was shown: nothing "
                "was written. Here is the draft again."
            )
            stale.append(True)
            return None
        return made

    save(profile, confirmed)
    return bool(stale)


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
    """Show the draft and its impact; ask once more if it changes sorted ones.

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
    """Offer a draft's next actions until one is chosen; say whether it is Save.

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


def _replacements(
    profile: Profile, group: UnknownGroup, answer: str, new: NewCategory | None
) -> Replacements:
    """Read the files and return their new text, taxonomy first."""
    writes: dict[Path, str] = {}
    if new is not None:
        taxonomy = profile.input_file(TAXONOMY_FILE_NAME)
        category_id, writes[taxonomy] = _with_category(taxonomy, group, new)
        then = f"then.category = {toml_string(category_id)}"
    elif answer == "t":
        then = "then.transfer_claim = true"
    else:
        then = f"then.category = {toml_string(answer)}"
    rules = profile.input_file(RULES_FILE_NAME)
    writes[rules] = _with_rule(rules, group, then)
    return writes


def _existing_group(answer: str, groups: Mapping[str, Any]) -> str | None:
    """Return the ID of the group the answer names by its ID or name, ignoring case.

    `?` shows groups by name, so a name must find its group, not start a new one.
    """
    for group_id, table in groups.items():
        if fold(answer) in {
            fold(str(group_id)),
            fold(table_name(table, str(group_id))),
        }:
            return str(group_id)
    return None


def _taxonomy(path: Path) -> tuple[str, dict[str, Any]]:
    """Return the taxonomy's text and its tables, empty when it does not parse."""
    text = path.read_text(encoding="utf-8") if path.exists() else "format = 1\n"
    try:
        return text, tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return text, {}


def _offered(group: UnknownGroup) -> str:
    """Return the direction the group's sum suggests for a new group."""
    return "income" if all(s > 0 for s in group.sums.values()) else "expense"


def _ask_new_category(profile: Profile, group: UnknownGroup) -> NewCategory:
    """Ask a new category's name and group, and a new group's direction.

    The taxonomy is read only to know whether the group is new; the answer is
    applied to the taxonomy read again under the lock.
    """
    _, document = _taxonomy(profile.input_file(TAXONOMY_FILE_NAME))
    name = input(f"{INDENT}name: ").strip()
    group_answer = input(f"{INDENT}group: ").strip()
    direction = None
    if _existing_group(group_answer, document.get("group", {})) is None:
        offered = _offered(group)
        direction = input(f"{INDENT}direction [{offered}]: ").strip() or offered
    return NewCategory(name, group_answer, direction)


def _with_category(
    path: Path, group: UnknownGroup, new: NewCategory
) -> tuple[str, str]:
    """Return the new category's ID and the taxonomy holding it.

    A group the taxonomy does not hold yet is added with the direction asked,
    or, if it was there when asked, the one the group's sum suggests.
    """
    text, document = _taxonomy(path)
    tables: list[str] = []
    groups = document.get("group", {})
    group_id = _existing_group(new.group, groups)
    if group_id is None:
        group_id = unique_id(slug(new.group), set(groups))
        direction = new.direction or _offered(group)
        tables.append(
            f"[group.{group_id}]\nname = {toml_string(new.group)}\n"
            f"direction = {toml_string(direction)}\n"
        )
    category_id = unique_id(slug(new.name), set(document.get("category", {})))
    tables.append(
        f"[category.{category_id}]\nname = {toml_string(new.name)}\n"
        f"group = {toml_string(group_id)}\n"
    )
    separator = "" if text.endswith("\n") else "\n"
    return category_id, text + separator + "".join(f"\n{table}" for table in tables)


def _condition(group: UnknownGroup) -> str:
    """Return the rule's `when` line: the group's normalised text, or its exact one.

    An exact group's text holds no letters, so the regex ignoring case cannot
    widen it. It is anchored at the very start and end of the text, since `$`
    would also match before a final newline.
    """
    if group.exact:
        pattern = rf"\A{re.escape(group.key)}\Z"
        return f"when.description_regex = {toml_string(pattern)}"
    return f"when.description_normalised = {toml_string(group.key)}"


def _with_rule(path: Path, group: UnknownGroup, then: str) -> str:
    """Return `rules.toml` with one more rule, matching the group's text.

    Its ID is suffixed past every ID the file already holds.
    """
    text = path.read_text(encoding="utf-8") if path.exists() else "format = 1\n"
    try:
        entries = tomllib.loads(text).get("rule", [])
    except tomllib.TOMLDecodeError:
        entries = []
    taken = {
        str(entry["id"])
        for entry in entries
        if isinstance(entry, dict) and "id" in entry
    }
    rule_id = unique_id("r-sort-" + slug(group.key), taken)
    block = "\n".join(
        [
            f"# sorted: {group.key}",
            "[[rule]]",
            f"id = {toml_string(rule_id)}",
            _condition(group),
            then,
        ]
    )
    separator = "" if text.endswith("\n") else "\n"
    return f"{text}{separator}\n{block}\n"
