# Copyright 2026 Therkel
"""What an answer changes: every transaction's classification before and after.

Both sides come from Gold's own classifier, over Silver as stored and the
decisions in force: before from the input files as they are, after from the
same files with the answer's new text. No second rule engine guesses.
"""

import shutil
import tempfile
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from budget.analytics import NothingPublishedError
from budget.decision_log import read_decision_log
from budget.gold.classification import classify, matches
from budget.gold.decisions import GoldDecision
from budget.gold.models import GoldTransaction
from budget.gold.store import GoldStore
from budget.gold.transactions import gold_transactions
from budget.inputs import ConfigurationError, ConfigurationSnapshot, load_configuration
from budget.inputs.rules import Rule
from budget.profiles import (
    ACCOUNTS_FILE_NAME,
    RULES_FILE_NAME,
    TAXONOMY_FILE_NAME,
    Profile,
)
from budget.silver import SilverStore
from budget.silver.models import Transaction
from budget.sorting.grouping import UNPAIRED
from budget.sorting.saving import Replacements, SortError

# The input files the configuration is loaded from.
_CONFIGURATION_FILES = (ACCOUNTS_FILE_NAME, TAXONOMY_FILE_NAME, RULES_FILE_NAME)


@dataclass(frozen=True)
class Outcome:
    """How one transaction is classified, and the rules that decided it."""

    transaction_type: str
    category_id: str | None
    rule_ids: tuple[str, ...]
    # The kind of review item it raises, such as `rule-conflict`, if any.
    review_kind: str | None


@dataclass(frozen=True)
class Change:
    """One transaction whose classification the answer changes."""

    transaction: GoldTransaction
    currency: str
    before: Outcome
    after: Outcome


type Kind = Literal["newly sorted", "sorted differently", "made unknown", "waiting"]


def kind(change: Change) -> Kind | None:
    """Name what a change does to its transaction, or `None` for nothing that counts.

    A claim left waiting for its other leg stays unknown, but is answered.
    """
    was = change.before.transaction_type != "unknown"
    now = change.after.transaction_type != "unknown"
    if was and now:
        same = (change.before.transaction_type, change.before.category_id) == (
            change.after.transaction_type,
            change.after.category_id,
        )
        return None if same else "sorted differently"
    if was:
        return "made unknown"
    if now:
        return "newly sorted"
    waiting = change.after.review_kind in UNPAIRED
    return "waiting" if waiting and change.before.review_kind not in UNPAIRED else None


@dataclass(frozen=True)
class Impact:
    """Every change an answer makes, the rules it adds and what it leaves alone."""

    rows: tuple[Change, ...]
    added: set[str]
    names: Mapping[str, str]
    after: Mapping[str, Outcome]
    rules: Mapping[str, Rule]
    matched: dict[str, Transaction]

    @property
    def overlapping(self) -> list[tuple[Rule, frozenset[str]]]:
        """Only rank existing rules when the operator opens the priority menu."""
        result = []
        for rule in self.rules.values():
            if rule.rule_id in self.added:
                continue
            shared = frozenset(
                i for i, t in self.matched.items() if matches(rule.when, t)
            )
            if shared:
                result.append((rule, shared))
        return sorted(result, key=lambda pair: (-pair[0].priority, pair[0].rule_id))

    def answers(self, transaction_ids: Collection[str]) -> bool:
        """Say whether it newly sorts any of them, or leaves one waiting.

        A transfer claim left waiting for its other leg counts, though it
        stays unknown; a review kind changing alone does not.
        """
        return any(
            kind(c) in {"newly sorted", "waiting"}
            for c in self.rows
            if c.transaction.transaction_id in transaction_ids
        )

    @property
    def of_sorted(self) -> tuple[Change, ...]:
        """Return the changes that sort a sorted transaction otherwise, in date order.

        One that only gains an agreeing rule at the same priority keeps its
        type and category, so it is not among them.
        """
        return tuple(
            c for c in self.rows if kind(c) in {"sorted differently", "made unknown"}
        )


def assess(profile: Profile, writes: Replacements) -> Impact | None:
    """Classify every transaction with and without the answer's files.

    Returns `None` when either side's files do not load: `check` names why
    when the answer is saved.
    """
    with SilverStore(profile, read_only=True) as store:
        silver = tuple(store.read().transactions)
    try:
        decisions = tuple(read_decision_log(profile).gold)
        before = load_configuration(profile)
        after = _answered(profile, writes)
    except ConfigurationError:
        return None
    transactions, old = _outcomes(silver, _Config(before), decisions)
    if _published(profile) != {
        i: (o.transaction_type, o.category_id) for i, o in old.items()
    }:
        message = (
            "the input files no longer classify the transactions as the current "
            "publication does, so an answer's impact cannot be shown truly; run "
            "`budget rebuild`, then sort again; nothing was written"
        )
        raise SortError(message)
    _, new = _outcomes(silver, _Config(after), decisions)
    added = after.rules.keys() - before.rules.keys()
    conditions = [after.rules[i].when for i in added]
    matched = {
        t.transaction_id: t
        for t in silver
        if t.transaction_id in new and any(matches(w, t) for w in conditions)
    }
    rows = []
    for t in transactions:
        i = t.transaction_id
        change = Change(t, after.accounts[t.account_id].currency, old[i], new[i])
        if i in matched or kind(change):
            rows.append(change)
    return Impact(
        tuple(rows),
        added,
        {i: c.name for i, c in after.taxonomy.categories.items()},
        new,
        after.rules,
        matched,
    )


def _published(profile: Profile) -> dict[str, tuple[str, str | None]]:
    """Return each published transaction's type and category, by ID."""
    with GoldStore(profile, read_only=True) as store:
        current = store.current()
        if current is None:
            raise NothingPublishedError
        gold = store.open(current.publication_id)
        transactions = gold.transactions(start_date=date.min, end_date=date.max)
        allocations = gold.category_allocations(start_date=date.min, end_date=date.max)
    categories = {a.transaction_id: a.category_id for a in allocations}
    return {
        t.transaction_id: (t.transaction_type, categories.get(t.transaction_id))
        for t in transactions
    }


type _Classified = tuple[tuple[GoldTransaction, ...], Mapping[str, Outcome]]


@dataclass(frozen=True)
class _Config:
    """Compare the full parsed configuration, including its unhashable mappings."""

    snapshot: ConfigurationSnapshot = field(hash=False)


@lru_cache(maxsize=4)
def _outcomes(
    silver: tuple[Transaction, ...],
    config: _Config,
    decisions: tuple[GoldDecision, ...],
) -> _Classified:
    classified = classify(gold_transactions(silver), silver, config.snapshot, decisions)
    categories = {a.transaction_id: a.category_id for a in classified.allocations}
    # A transaction's own item comes before any naming a decision.
    reviews = {
        tid: item.kind
        for item in reversed(classified.review_items)
        for tid in item.transaction_ids
    }
    # Read-only: a kept classification is handed to every caller that asks.
    return classified.transactions, MappingProxyType(
        {
            t.transaction_id: Outcome(
                t.transaction_type,
                categories.get(t.transaction_id),
                t.classification.rule_ids,
                reviews.get(t.transaction_id),
            )
            for t in classified.transactions
        }
    )


def _answered(profile: Profile, writes: Replacements) -> ConfigurationSnapshot:
    """Run the standard parser on temporary copies before touching the inputs."""
    with tempfile.TemporaryDirectory(dir=profile.root) as folder:
        for name in _CONFIGURATION_FILES:
            source = profile.input_file(name)
            if source.exists():
                shutil.copyfile(source, Path(folder) / name)
        for path, text in writes.items():
            (Path(folder) / path.name).write_text(text, encoding="utf-8", newline="\n")
        return load_configuration(replace(profile, inputs=Path(folder)))
