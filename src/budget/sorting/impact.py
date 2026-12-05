# Copyright 2026 Therkel
"""What an answer changes: every transaction's classification before and after.

Both sides come from Gold's own classifier, over Silver as stored and the
decisions in force: before from the input files as they are, after from the
same files with the answer's new text. No second rule engine guesses.
"""

import shutil
import tempfile
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from types import MappingProxyType
from typing import Final, Literal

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
from budget.silver.models import SilverResult
from budget.sorting.saving import Replacements

# The input files the configuration is loaded from.
_CONFIGURATION_FILES = (ACCOUNTS_FILE_NAME, TAXONOMY_FILE_NAME, RULES_FILE_NAME)


class UnpublishedInputsError(Exception):
    """The input files no longer classify as the current publication does."""

    def __init__(self) -> None:
        """Say why no answer's impact can be shown, and what to run."""
        super().__init__(
            "the input files no longer classify the transactions as the current "
            "publication does, so an answer's impact cannot be shown truly; run "
            "`budget rebuild`, then sort again; nothing was written"
        )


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

# The review kinds of a transaction claimed as a transfer but not paired yet.
WAITING: Final = frozenset({"unmatched-transfer", "ambiguous-transfer"})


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
    waiting = change.after.review_kind in WAITING
    return "waiting" if waiting and change.before.review_kind not in WAITING else None


@dataclass(frozen=True)
class Impact:
    """Every change an answer makes, the rules it adds and what it leaves alone."""

    changes: tuple[Change, ...]
    # Every transaction an added rule matches or whose classification changes,
    # as `changes` orders them; one left as it was has `before` equal to `after`.
    rows: tuple[Change, ...]
    added: tuple[Rule, ...]
    # Each category's name by ID, as the answered taxonomy names it.
    names: Mapping[str, str]
    # Every transaction's outcome with the answer, by ID.
    after: Mapping[str, Outcome]
    # Each rule's priority by ID, as the answered rules give it.
    priorities: Mapping[str, int]
    # The transactions an added rule matches, whether or not it decides them.
    matched: frozenset[str]
    # Each other rule that also matches some of them, with those it matches,
    # the highest priority first.
    overlapping: tuple[tuple[Rule, frozenset[str]], ...]

    def answers(self, transaction_ids: Collection[str]) -> bool:
        """Say whether it classifies any of them otherwise, not only by more rules.

        A transfer claim left waiting for its other leg counts: its review
        item changes, though it stays unknown.
        """
        return any(
            replace(c.before, rule_ids=()) != replace(c.after, rule_ids=())
            for c in self.changes
            if c.transaction.transaction_id in transaction_ids
        )

    def of(self, wanted: Kind) -> tuple[Change, ...]:
        """Return the changes of one kind."""
        return tuple(c for c in self.changes if kind(c) == wanted)

    @property
    def of_sorted(self) -> tuple[Change, ...]:
        """Return the changes that sort a sorted transaction otherwise, in date order.

        One that only gains an agreeing rule at the same priority keeps its
        type and category, so it is not among them.
        """
        return tuple(
            c for c in self.changes if kind(c) in {"sorted differently", "made unknown"}
        )

    @property
    def unchanged(self) -> int:
        """How many transactions keep their type and category."""
        return len(self.after) - sum(kind(c) is not None for c in self.changes)


def assess(profile: Profile, writes: Replacements) -> Impact | None:
    """Classify every transaction with and without the answer's files.

    Returns `None` when either side's files do not load: `check` names why
    when the answer is saved.
    """
    with SilverStore(profile, read_only=True) as store:
        silver = store.read()
    try:
        decisions = read_decision_log(profile).gold
        before = load_configuration(profile)
        with _answered(profile, writes) as answered:
            after = load_configuration(answered)
    except ConfigurationError:
        return None
    transactions, old = _outcomes(silver, before, decisions)
    if _published(profile) != {
        tid: (o.transaction_type, o.category_id) for tid, o in old.items()
    }:
        raise UnpublishedInputsError
    _, new = _outcomes(silver, after, decisions)
    added = tuple(r for i, r in after.rules.items() if i not in before.rules)
    matched = _matched(silver, new, added)
    each = tuple(
        Change(
            t,
            after.accounts[t.account_id].currency,
            old[t.transaction_id],
            new[t.transaction_id],
        )
        for t in transactions
    )
    return Impact(
        changes=tuple(c for c in each if c.before != c.after),
        rows=tuple(
            c
            for c in each
            if c.transaction.transaction_id in matched or kind(c) is not None
        ),
        added=added,
        names={i: c.name for i, c in after.taxonomy.categories.items()},
        after=new,
        priorities={i: r.priority for i, r in after.rules.items()},
        matched=matched,
        overlapping=_overlapping(silver, matched, after, added),
    )


def _matched(
    silver: SilverResult, booked: Mapping[str, Outcome], rules: Sequence[Rule]
) -> frozenset[str]:
    """Return the booked transactions any of the rules matches."""
    return frozenset(
        t.transaction_id
        for t in silver.transactions
        if t.transaction_id in booked and any(matches(r.when, t) for r in rules)
    )


def _overlapping(
    silver: SilverResult,
    matched: frozenset[str],
    after: ConfigurationSnapshot,
    added: Sequence[Rule],
) -> tuple[tuple[Rule, frozenset[str]], ...]:
    """Return each other rule matching any of `matched`, with those it matches.

    The highest priority comes first, then by ID.
    """
    mine = {r.rule_id for r in added}
    found = []
    for rule in after.rules.values():
        shared = frozenset(
            t.transaction_id
            for t in silver.transactions
            if t.transaction_id in matched and matches(rule.when, t)
        )
        if rule.rule_id not in mine and shared:
            found.append((rule, shared))
    return tuple(sorted(found, key=lambda each: (-each[0].priority, each[0].rule_id)))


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

# The last few classifications, by what they classified. Saving measures an
# answer again under the lock, and a saved answer's files are the next
# answer's "before", so a session asks for the same ones again and again.
_RECENT: Final[dict[tuple[object, ...], _Classified]] = {}
_KEPT: Final = 4


def _outcomes(
    silver: SilverResult,
    configuration: ConfigurationSnapshot,
    decisions: Sequence[GoldDecision],
) -> _Classified:
    """Classify every booked transaction; return them and each one's outcome.

    A classification is kept by its transactions, the configuration's
    fingerprint and the decisions, which are all it reads.
    """
    key = (tuple(silver.transactions), configuration.fingerprint, tuple(decisions))
    if key not in _RECENT:
        if len(_RECENT) >= _KEPT:
            del _RECENT[next(iter(_RECENT))]
        _RECENT[key] = _classified(silver, configuration, decisions)
    return _RECENT[key]


def _classified(
    silver: SilverResult,
    configuration: ConfigurationSnapshot,
    decisions: Sequence[GoldDecision],
) -> _Classified:
    """Classify every booked transaction with Gold's own classifier."""
    classified = classify(
        gold_transactions(silver.transactions),
        silver.transactions,
        configuration,
        decisions,
    )
    categories = {a.transaction_id: a.category_id for a in classified.allocations}
    rules = {line.transaction_id: line.rule_ids for line in classified.lineage}
    # A transaction's own item comes before any naming a decision.
    reviews: dict[str, str] = {}
    for item in classified.review_items:
        for transaction_id in item.transaction_ids:
            reviews.setdefault(transaction_id, item.kind)
    # Read-only: a kept classification is handed to every caller that asks.
    return classified.transactions, MappingProxyType(
        {
            t.transaction_id: Outcome(
                t.transaction_type,
                categories.get(t.transaction_id),
                rules[t.transaction_id],
                reviews.get(t.transaction_id),
            )
            for t in classified.transactions
        }
    )


@contextmanager
def _answered(profile: Profile, writes: Replacements) -> Iterator[Profile]:
    """Yield the profile reading its configuration from a copy holding `writes`.

    The copy sits in the test root for a test profile, else in the system's
    temporary folder, and is removed afterwards.
    """
    with tempfile.TemporaryDirectory(dir=profile.root) as folder:
        for name in _CONFIGURATION_FILES:
            source = profile.input_file(name)
            if source.exists():
                shutil.copyfile(source, Path(folder) / name)
        for path, text in writes.items():
            (Path(folder) / path.name).write_text(text, encoding="utf-8", newline="\n")
        yield replace(profile, inputs=Path(folder))
