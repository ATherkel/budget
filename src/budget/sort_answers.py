# Copyright 2026 Therkel
"""Turn an answer to a sort group into a rule, measure it, and save it.

Like `budget.sorting`, this knows nothing of a terminal. A draft is measured
by Gold's own classifier before anything is written, and saving appends the
draft's rule to `rules.toml` under the writer lock and publishes Gold.
"""

from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from types import MappingProxyType

from budget.analytics import NothingPublishedError
from budget.codeversion import require_committed_code
from budget.gold.classification import classify
from budget.gold.store import GoldStore
from budget.inputs.rules import AssignCategory, Rule, RuleConditions
from budget.locking import writer_lock
from budget.profiles import RULES_FILE_NAME, Profile
from budget.rebuilding import (
    GoldRebuild,
    read_household_inputs,
    rebuild_from_gold,
    require_stores,
)
from budget.silver import SilverStore
from budget.sorting import Group
from budget.suggesting import slug, toml_string


@dataclass(frozen=True)
class Draft:
    """An answer's rule, not yet written: its group and what it would add."""

    group: Group
    rule_id: str
    contains: str
    category_id: str

    @property
    def rule(self) -> Rule:
        """The rule as Gold's classifier reads it."""
        return Rule(
            rule_id=self.rule_id,
            priority=0,
            when=RuleConditions(description_contains=(self.contains,)),
            then=AssignCategory(self.category_id),
        )

    @property
    def text(self) -> str:
        """The rule as the `[[rule]]` block appended to `rules.toml`."""
        return (
            "[[rule]]\n"
            f"id = {toml_string(self.rule_id)}\n"
            f"when.description_contains = {toml_string(self.contains)}\n"
            f"then.category = {toml_string(self.category_id)}\n"
        )


@dataclass(frozen=True)
class Impact:
    """What a draft would do, measured against the current publication."""

    sorted_in_group: int
    group_size: int


class UnknownCategoryError(ValueError):
    """An answer named a category `taxonomy.toml` does not declare."""

    def __init__(self, category_id: str) -> None:
        """Name the category the answer asked for."""
        super().__init__(f'taxonomy.toml has no category "{category_id}"')


def category_draft(profile: Profile, group: Group, category_id: str) -> Draft:
    """Draft the rule that files every text holding the group's shop name.

    Its ID is `r-sort-` and the shop name's slug, suffixed past the rule IDs
    `rules.toml` already holds. A category the taxonomy lacks is refused.
    """
    configuration = read_household_inputs(profile).configuration
    if category_id not in configuration.taxonomy.categories:
        raise UnknownCategoryError(category_id)
    return _draft(group, category_id, configuration.rules)


def _draft(group: Group, category_id: str, taken: Collection[str]) -> Draft:
    """Draft the group's rule under an ID that none of `taken` holds."""
    wanted = f"r-sort-{slug(group.name)}"
    rule_id, number = wanted, 2
    while rule_id in taken:
        rule_id, number = f"{wanted}-{number}", number + 1
    return Draft(group, rule_id, group.name, category_id)


def measure(profile: Profile, draft: Draft) -> Impact:
    """Classify the current publication again with the draft's rule added."""
    household = read_household_inputs(profile)
    configuration = household.configuration
    rules = MappingProxyType({**configuration.rules, draft.rule.rule_id: draft.rule})
    with SilverStore(profile, read_only=True) as silver:
        facts = silver.read().transactions
    with GoldStore(profile, read_only=True) as store:
        publication = store.current()
        if publication is None:
            raise NothingPublishedError
        published = store.open(publication.publication_id).transactions(
            start_date=date.min, end_date=date.max, account_ids=None
        )
    classified = classify(
        published, facts, replace(configuration, rules=rules), household.log.gold
    )
    after = {t.transaction_id: t.transaction_type for t in classified.transactions}
    in_group = [t.transaction_id for t in draft.group.transactions]
    return Impact(
        sorted_in_group=sum(after[tid] != "unknown" for tid in in_group),
        group_size=len(in_group),
    )


def save(profile: Profile, draft: Draft) -> GoldRebuild:
    """Append the draft's rule to `rules.toml` and publish Gold from it."""
    with writer_lock(profile) as lock:
        require_committed_code(lock.profile)
        require_stores(lock.profile)
        path = lock.profile.input_file(RULES_FILE_NAME)
        text = path.read_text(encoding="utf-8")
        separator = "\n" if text.endswith("\n") else "\n\n"
        path.write_text(f"{text}{separator}{draft.text}", encoding="utf-8")
        inputs = read_household_inputs(lock.profile)
        return rebuild_from_gold(lock, now=datetime.now(UTC), inputs=inputs)
