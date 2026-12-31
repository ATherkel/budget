# Copyright 2026 Therkel
"""The answers saved as "not sure": list them, and confirm or change each one.

The mark lives on a rule in `rules.toml` and never changes what the rule
classifies, so confirming one writes the file and publishes nothing.
"""

import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from budget.analytics import NothingPublishedError
from budget.gold.store import GoldStore
from budget.inputs.rules import Rule
from budget.locking import writer_lock
from budget.profiles import RULES_FILE_NAME, Profile
from budget.rebuilding import read_household_inputs
from budget.sort_answers import (
    Saved,
    UnknownCategoryError,
    publish_rules,
    replace_file,
)

_UNSURE_LINE = re.compile(r"\s*unsure\s*=\s*true\s*(#.*)?")
_CATEGORY_LINE = re.compile(r"^(\s*then\.category\s*=\s*)\"[^\"]*\"")


@dataclass(frozen=True)
class UnsureRule:
    """One unsure rule and the money out of what it sorts."""

    rule: Rule
    transactions: int
    money_out: Decimal


def unsure_rules(profile: Profile) -> tuple[UnsureRule, ...]:
    """Return the unsure rules, the most money out first, then the most rows."""
    rules = [
        r
        for r in read_household_inputs(profile).configuration.rules.values()
        if r.unsure
    ]
    with GoldStore(profile, read_only=True) as store:
        publication = store.current()
        if publication is None:
            raise NothingPublishedError
        published = store.open(publication.publication_id).transactions(
            start_date=date.min, end_date=date.max, account_ids=None
        )
    found = []
    for rule in rules:
        covered = [t for t in published if rule.rule_id in t.classification.rule_ids]
        out = -sum((t.amount for t in covered if t.amount < 0), Decimal(0))
        found.append(UnsureRule(rule, len(covered), out))
    return tuple(
        sorted(found, key=lambda u: (-u.money_out, -u.transactions, u.rule.rule_id))
    )


class RuleNotEditableError(ValueError):
    """`rules.toml` spells the rule in a way sorting does not rewrite."""

    def __init__(self, rule_id: str) -> None:
        """Name the rule to edit by hand."""
        super().__init__(f"edit rule {rule_id} in rules.toml by hand")


def confirm(profile: Profile, rule_id: str) -> None:
    """Clear the rule's unsure mark, under the writer lock."""
    with writer_lock(profile) as lock:
        path = lock.profile.input_file(RULES_FILE_NAME)
        text = path.read_text(encoding="utf-8")
        edited = _edit_block(text, rule_id, _without_unsure_line(rule_id))
        replace_file(path, edited.encode())


def change(profile: Profile, rule_id: str, category_id: str) -> Saved:
    """File the rule's transactions under `category_id`, sure this time.

    The rule's category changes and its mark goes, then Gold is published.
    """
    taxonomy = read_household_inputs(profile).configuration.taxonomy
    if category_id not in taxonomy.categories:
        raise UnknownCategoryError(category_id)

    def recategorised(lines: list[str]) -> list[str]:
        kept = [line for line in lines if not _UNSURE_LINE.fullmatch(line.rstrip())]
        edited = [_CATEGORY_LINE.sub(rf'\g<1>"{category_id}"', line) for line in kept]
        if edited == kept:
            raise RuleNotEditableError(rule_id)
        return edited

    return publish_rules(
        profile, lambda text: _edit_block(text, rule_id, recategorised)
    )


def _without_unsure_line(rule_id: str) -> Callable[[list[str]], list[str]]:
    """Return an edit that drops a block's `unsure = true` line."""

    def edit(lines: list[str]) -> list[str]:
        kept = [line for line in lines if not _UNSURE_LINE.fullmatch(line.rstrip())]
        if len(kept) == len(lines):
            raise RuleNotEditableError(rule_id)
        return kept

    return edit


def _edit_block(text: str, rule_id: str, edit: Callable[[list[str]], list[str]]) -> str:
    """Apply `edit` to the lines of the `[[rule]]` block whose ID is `rule_id`.

    A block runs from its `[[rule]]` line to the next table header.
    """
    lines = text.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.lstrip().startswith("[")]
    for start, end in zip(starts, [*starts[1:], len(lines)], strict=True):
        block = lines[start:end]
        if lines[start].strip() == "[[rule]]" and _block_id(block) == rule_id:
            return "".join([*lines[:start], *edit(block), *lines[end:]])
    raise RuleNotEditableError(rule_id)


def _block_id(block: list[str]) -> str | None:
    """Return the ID one `[[rule]]` block declares, if it parses alone."""
    try:
        entries = tomllib.loads("".join(block)).get("rule", [])
    except tomllib.TOMLDecodeError:
        return None
    found = entries[0].get("id") if entries else None
    return found if isinstance(found, str) else None
