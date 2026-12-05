# Copyright 2026 Therkel
"""The categories one can answer with, and the one a bank label suggests."""

import tomllib
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from budget.inputs.rules import fold
from budget.profiles import TAXONOMY_FILE_NAME, Profile
from budget.silver import SilverStore
from budget.sorting.grouping import UnknownGroup
from budget.suggesting import slug

# Each group's name, then its categories' IDs and names, in file order.
type Listed = tuple[tuple[str, tuple[tuple[str, str], ...]], ...]


def taxonomy(profile: Profile) -> dict[str, Any]:
    """Read `taxonomy.toml` as TOML, or nothing when it is missing or unreadable.

    `check` judges the file; this only needs what it can read of it.
    """
    path = profile.input_file(TAXONOMY_FILE_NAME)
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def table_name(table: object, default: str) -> str:
    """Return a taxonomy table's `name`, or `default` when it has none."""
    return str(table.get("name", default)) if isinstance(table, dict) else default


def categories(document: Mapping[str, Any]) -> Listed:
    """Return each group's name and its categories' IDs and names, in file order."""
    groups = document.get("group", {})
    tables = document.get("category", {})
    listed = []
    for group_id, group in groups.items():
        members = tuple(
            (str(category_id), table_name(category, str(category_id)))
            for category_id, category in tables.items()
            if isinstance(category, dict) and category.get("group") == group_id
        )
        if members:
            listed.append((table_name(group, str(group_id)), members))
    return tuple(listed)


def numbers(document: Mapping[str, Any]) -> dict[str, int]:
    """Return each category's number, from 1 in file order.

    `n` appends a category, so a number once shown never moves.
    """
    tables = document.get("category", {})
    return {
        str(category_id): number
        for number, category_id in enumerate(tables, start=1)
    }


type Labels = tuple[str, str | None]

# The bank categories that say the bank itself did not categorise, folded.
# They name no category, so they never suggest one.
_BANK_UNCATEGORISED: Final = frozenset({"ukategoriseret"})


@dataclass(frozen=True)
class Suggestion:
    """What Enter answers: the category a bank label names, or a transfer."""

    # A category's ID, or `t` for a transfer claim.
    category_id: str
    name: str
    # Why it is suggested: the bank's label as shown, or the pairs found.
    label: str


def bank_labels(profile: Profile) -> Mapping[str, Labels]:
    """Return each Silver transaction's bank labels by ID; none before a build.

    Gold carries no bank labels, and shares its transaction IDs with Silver.
    """
    with SilverStore(profile, read_only=True) as store:
        transactions = store.read().transactions if store.is_built() else ()
    return {
        t.transaction_id: (t.bank_category, t.bank_subcategory)
        for t in transactions
        if t.bank_category is not None
    }


def suggest_transfer(group: UnknownGroup) -> Suggestion | None:
    """Suggest a transfer for a group holding a pair that looks like one."""
    pairs = group.transfer_pairs
    if not pairs:
        return None
    noun = "pair" if pairs == 1 else "pairs"
    return Suggestion("t", "transfer", f"{pairs} {noun} in and out on the same day")


def suggest(
    group: UnknownGroup, labels: Mapping[str, Labels], listed: Listed
) -> Suggestion | None:
    """Suggest the category the group's commonest bank label pair names.

    It names one when the category's ID is the one `suggest-rules` drafts for
    the pair, or its name is the pair's subcategory (its category, without
    one), ignoring case. A tie goes to the pair first in order.
    """
    counts = Counter(
        labels[t.transaction_id]
        for t in group.transactions
        if t.transaction_id in labels
        and fold(labels[t.transaction_id][0]) not in _BANK_UNCATEGORISED
    )
    if not counts:
        return None
    category, subcategory = min(
        counts, key=lambda pair: (-counts[pair], pair[0], pair[1] or "")
    )
    wanted_id = f"{slug(category)}-{slug(subcategory or 'other')}"
    wanted_name = fold(subcategory or category)
    label = category if subcategory is None else f"{category} / {subcategory}"
    for _, members in listed:
        for category_id, name in members:
            if category_id == wanted_id or fold(name) == wanted_name:
                return Suggestion(category_id, name, label)
    return None
