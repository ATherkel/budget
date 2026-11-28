# Copyright 2026 Therkel
"""Turn an answer into rules and categories, checked by `check`, then published."""

import tomllib
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from budget import checking
from budget.backups import back_up
from budget.inputs.rules import fold
from budget.locking import writer_lock
from budget.profiles import (
    PRODUCTION_PROFILE_NAME,
    RULES_FILE_NAME,
    TAXONOMY_FILE_NAME,
    Profile,
)
from budget.rebuilding import rebuild_from_gold
from budget.sorting.grouping import UnknownGroup
from budget.sorting.reports import INDENT, progress, say
from budget.sorting.suggestion import table_name
from budget.suggesting import slug, toml_string, unique_id


def classify(profile: Profile, group: UnknownGroup, answer: str) -> None:
    """Turn a category, `t` or `n` into the files' new text, then write it."""
    writes: dict[Path, str] = {}
    if answer == "n":
        taxonomy = profile.input_file(TAXONOMY_FILE_NAME)
        category_id, writes[taxonomy] = _with_category(taxonomy, group)
        then = f"then.category = {toml_string(category_id)}"
    elif answer == "t":
        then = "then.transfer_claim = true"
    else:
        then = f"then.category = {toml_string(answer)}"
    rules = profile.input_file(RULES_FILE_NAME)
    writes[rules] = _with_rule(rules, group, then)
    _write_checked(profile, writes)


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


def _with_category(path: Path, group: UnknownGroup) -> tuple[str, str]:
    """Ask a new category's name and group; return its ID and the new taxonomy.

    A group the taxonomy does not hold yet is added, and its direction asked,
    offering the one the group's sum suggests.
    """
    text = path.read_text(encoding="utf-8") if path.exists() else "format = 1\n"
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        document = {}
    name = input(f"{INDENT}name: ").strip()
    group_answer = input(f"{INDENT}group: ").strip()
    tables: list[str] = []
    groups = document.get("group", {})
    group_id = _existing_group(group_answer, groups)
    if group_id is None:
        group_id = unique_id(slug(group_answer), set(groups))
        offered = "income" if all(s > 0 for s in group.sums.values()) else "expense"
        direction = input(f"{INDENT}direction [{offered}]: ").strip() or offered
        tables.append(
            f"[group.{group_id}]\nname = {toml_string(group_answer)}\n"
            f"direction = {toml_string(direction)}\n"
        )
    category_id = unique_id(slug(name), set(document.get("category", {})))
    tables.append(
        f"[category.{category_id}]\nname = {toml_string(name)}\n"
        f"group = {toml_string(group_id)}\n"
    )
    separator = "" if text.endswith("\n") else "\n"
    return category_id, text + separator + "".join(f"\n{table}" for table in tables)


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
            f"when.description_normalised = {toml_string(group.key)}",
            then,
        ]
    )
    separator = "" if text.endswith("\n") else "\n"
    return f"{text}{separator}\n{block}\n"


def _write_checked(profile: Profile, writes: Mapping[Path, str]) -> None:
    """Write the files, then publish them, or put them back if `check` refuses.

    A refusal is shown with every problem `check` names, and nothing is left
    written, so the same group is asked again.
    """
    before = {path: path.read_bytes() if path.exists() else None for path in writes}
    for path, text in writes.items():
        path.write_text(text, encoding="utf-8", newline="\n")
    found = checking.check(profile)
    problems = (*found.problems, *found.mismatches)
    if problems:
        _put_back(before)
        for problem in problems:
            say(problem)
        say("Nothing was written.")
        say("")
        return
    _publish(profile)


def _put_back(before: Mapping[Path, bytes | None]) -> None:
    """Return each file to what it held, removing one that did not exist."""
    for path, content in before.items():
        if content is None:
            path.unlink()
        else:
            path.write_bytes(content)


def _publish(profile: Profile) -> None:
    """Publish Gold from the written files, then show the progress line."""
    with writer_lock(profile) as lock:
        rebuilt = rebuild_from_gold(lock, now=datetime.now(UTC))
        # Every production write is followed by a set covering it, as for
        # `budget rebuild`.
        if profile.name == PRODUCTION_PROFILE_NAME and rebuilt.published:
            written = back_up(lock, now=datetime.now(UTC))
            say(f"Backup   backup set {written.name} written")
    say(progress(profile))
    say("")
