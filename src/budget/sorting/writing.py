# Copyright 2026 Therkel
"""Append one answer or a batch of transfer rules to the current input text."""

import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, override

from budget.inputs.rules import fold
from budget.profiles import RULES_FILE_NAME, TAXONOMY_FILE_NAME, Profile
from budget.sorting.grouping import UnknownGroup
from budget.sorting.menus import BACK
from budget.sorting.reports import INDENT
from budget.sorting.saving import Replacements
from budget.sorting.suggestion import table_name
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
    rules: Sequence[tuple[UnknownGroup, Sequence[str]]],
    answer: str = "t",
    new: NewCategory | None = None,
) -> Replacements:
    """Parse each file once per proposal, preserving comments and existing IDs."""
    writes: dict[Path, str] = {}
    if new:
        taxonomy = profile.input_file(TAXONOMY_FILE_NAME)
        answer, writes[taxonomy] = _with_category(taxonomy, rules[0][0], new)
    then = (
        "then.transfer_claim = true"
        if answer == "t" and not new
        else f"then.category = {toml_string(answer)}"
    )
    path = profile.input_file(RULES_FILE_NAME)
    text, document = _read(path)
    taken = {
        str(r["id"])
        for r in document.get("rule", [])
        if isinstance(r, dict) and "id" in r
    }
    blocks = [text.removesuffix("\n")]
    for group, lines in rules:
        rule_id = unique_id("r-sort-" + slug(group.key), taken)
        taken.add(rule_id)
        blocks.extend(("", f"# sorted: {group.key}", "[[rule]]"))
        blocks.extend((f"id = {toml_string(rule_id)}", *lines, then))
    writes[path] = "\n".join(blocks) + "\n"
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


def _read(path: Path) -> tuple[str, dict[str, Any]]:
    """Return the input text and its tables, empty when it does not parse."""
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
    _, document = _read(profile.input_file(TAXONOMY_FILE_NAME))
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
    text, document = _read(path)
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


class Strategy(StrEnum):
    """How a rule's text is compared with a description."""

    EXACT = "exact"
    CONTAINS = "contains"
    STARTS_WITH = "starts with"
    REGEX = "regex"
    NORMALISED = "normalised"


@dataclass(frozen=True)
class TextMatch:
    """The text a rule matches descriptions with, and how."""

    strategy: Strategy
    pattern: str

    @override
    def __str__(self) -> str:
        """Say it as the draft shows it, such as `contains "netto"`."""
        return f'{self.strategy} "{self.pattern}"'


def group_text(group: UnknownGroup) -> TextMatch:
    """Return the text a group's own rule matches: normalised, or exact without it.

    A description that normalises to no letters is matched by its exact text.
    """
    return TextMatch(Strategy.EXACT if group.exact else Strategy.NORMALISED, group.key)


def invalid(text: TextMatch) -> str | None:
    """Say why the text cannot make a rule, empty or a bad regex, or `None`.

    A regex is compiled as a rule applies it: ignoring case.
    """
    if not text.pattern:
        return "enter at least one character"
    if text.strategy is not Strategy.REGEX:
        return None
    try:
        re.compile(text.pattern, re.IGNORECASE)
    except re.error as error:
        return f"{error}; check the regular-expression syntax and try again"
    return None


def condition(text: TextMatch) -> str:
    """Return the rule's `when` line for its text.

    Exact text is a regex of the escaped text, anchored at the very start and
    end, since `$` would also match before a final newline.
    """
    pattern = text.pattern
    strategy = text.strategy
    if strategy is Strategy.EXACT:
        pattern = rf"\A{re.escape(pattern)}\Z"
        strategy = Strategy.REGEX
    key = strategy.replace(" ", "_")
    return f"when.description_{key} = {toml_string(pattern)}"
