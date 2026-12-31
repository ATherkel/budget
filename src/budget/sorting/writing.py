# Copyright 2026 Therkel
"""Turn an answer into rules and categories: the files' new text.

The person is asked everything first, with no lock held; the files are read
and their new text made only once `saving` holds the writer lock.
"""

import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from budget.inputs.rules import fold
from budget.profiles import RULES_FILE_NAME, TAXONOMY_FILE_NAME, Profile
from budget.sorting.grouping import UnknownGroup
from budget.sorting.menus import BACK
from budget.sorting.reports import INDENT
from budget.sorting.saving import Replacements
from budget.sorting.suggestion import table_name
from budget.sorting.text_match import condition, group_text
from budget.suggesting import slug, toml_string, unique_id


@dataclass(frozen=True)
class NewCategory:
    """What `n` asks: the category's name and its group's ID or name.

    `direction` is asked only for a group the taxonomy did not hold when asked.
    """

    name: str
    group: str
    direction: str | None


def replacements(
    profile: Profile,
    group: UnknownGroup,
    answer: str,
    new: NewCategory | None,
    lines: Sequence[str],
) -> Replacements:
    """Read the files and return their new text, taxonomy first.

    `lines` are the rule's lines between its ID and its outcome, such as
    `priority = 1` and `when.account = "x"`.
    """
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
    writes[rules] = _with_rule(rules, group, lines, then)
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


def ask_new_category(profile: Profile, group: UnknownGroup) -> NewCategory | None:
    """Ask a new category's name and group, and a new group's direction.

    `b` asks the question before again; at the name it is `None`, back to
    the group sorted. The taxonomy is read only to know whether the group is
    new; the answer is applied to the taxonomy read again under the lock.
    """
    _, document = _taxonomy(profile.input_file(TAXONOMY_FILE_NAME))
    while (name := _typed("name")) is not None:
        while (group_answer := _typed("group")) is not None:
            if _existing_group(group_answer, document.get("group", {})) is not None:
                return NewCategory(name, group_answer, None)
            offered = _offered(group)
            direction = _typed(f"direction [{offered}]")
            if direction is not None:
                return NewCategory(name, group_answer, direction or offered)
    return None


def _typed(question: str) -> str | None:
    """Ask one question of a new category; `None` if `b` goes back."""
    typed = input(f"{INDENT}{question} ({BACK} back): ").strip()
    return None if typed.lower() == BACK else typed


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


def transfer_rules(profile: Profile, groups: Sequence[UnknownGroup]) -> Replacements:
    """Read `rules.toml` and return it with a transfer rule for each group.

    Each rule matches its group's own text, as an answer's draft starts.
    """
    path = profile.input_file(RULES_FILE_NAME)
    text = _rules_text(path)
    for group in groups:
        lines = (condition(group_text(group)),)
        text = _rule_added(text, group, lines, "then.transfer_claim = true")
    return {path: text}


def _rules_text(path: Path) -> str:
    """Return `rules.toml` as it is, or an empty one when it is missing."""
    return path.read_text(encoding="utf-8") if path.exists() else "format = 1\n"


def _with_rule(path: Path, group: UnknownGroup, lines: Sequence[str], then: str) -> str:
    """Return `rules.toml` with one more rule, named for the group."""
    return _rule_added(_rules_text(path), group, lines, then)


def _rule_added(text: str, group: UnknownGroup, lines: Sequence[str], then: str) -> str:
    """Return the rules text with one more rule, named for the group.

    Its ID is suffixed past every ID the text already holds.
    """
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
            *lines,
            then,
        ]
    )
    separator = "" if text.endswith("\n") else "\n"
    return f"{text}{separator}\n{block}\n"
