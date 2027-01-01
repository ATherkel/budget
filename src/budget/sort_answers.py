# Copyright 2026 Therkel
"""Turn an answer to a sort group into a rule, measure it, and save it.

Like `budget.sorting`, this knows nothing of a terminal. A draft is measured
by Gold's own classifier before anything is written, and saving appends the
draft's rule to `rules.toml` under the writer lock and publishes Gold.
"""

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from types import MappingProxyType

from budget.analytics import NothingPublishedError
from budget.backups import (
    BACKUP_FAILURES,
    BackupSet,
    back_up,
    require_backup_allowed,
)
from budget.codeversion import require_committed_code
from budget.gold import (
    ClassificationReviewItem,
    GoldCategoryAllocation,
    GoldTransaction,
)
from budget.gold.classification import classify, matches
from budget.gold.models import ClassificationReviewKind
from budget.gold.store import GoldStore
from budget.inputs import load_configuration
from budget.inputs.rules import AssignCategory, ClaimTransfer, Rule, RuleConditions
from budget.inputs.taxonomy import Category, CategoryGroup
from budget.locking import WriterLock, writer_lock
from budget.profiles import (
    PRODUCTION_PROFILE_NAME,
    RULES_FILE_NAME,
    TAXONOMY_FILE_NAME,
    Profile,
)
from budget.rebuilding import (
    GoldRebuild,
    read_household_inputs,
    rebuild_from_gold,
    require_stores,
)
from budget.silver import SilverStore
from budget.sorting import Group, SortTransaction
from budget.suggesting import slug, toml_string


@dataclass(frozen=True)
class Draft:
    """An answer's rule, not yet written: its group and what it would add."""

    group: Group
    rule_id: str
    when: RuleConditions
    then: AssignCategory | ClaimTransfer
    # Saved as "not sure": sorted all the same, and listed by `sort --unsure`.
    unsure: bool = False
    # A category the answer adds to `taxonomy.toml`, saved with the rule.
    new_category: Category | None = None
    # A group the answer adds with its new category, when none fit.
    new_group: CategoryGroup | None = None
    # Left at 0 unless the owner picks one: sort never raises it by itself.
    priority: int = 0

    @property
    def rule(self) -> Rule:
        """The rule as Gold's classifier reads it."""
        return Rule(
            rule_id=self.rule_id,
            priority=self.priority,
            when=self.when,
            then=self.then,
            unsure=self.unsure,
        )

    @property
    def text(self) -> str:
        """The rule as the `[[rule]]` block appended to `rules.toml`."""
        return (
            "[[rule]]\n"
            f"id = {toml_string(self.rule_id)}\n"
            + (f"priority = {self.priority}\n" if self.priority else "")
            + ("unsure = true\n" if self.unsure else "")
            + _when_text(self.when)
            + _then_text(self.then)
        )


def _when_text(when: RuleConditions) -> str:
    """Spell the conditions a sort draft can hold as `rules.toml` does."""
    fields = {
        "account": when.account,
        "description_contains": next(iter(when.description_contains), None),
        "description_starts_with": next(iter(when.description_starts_with), None),
        "description_regex": next(iter(when.description_regex), None),
        "amount_sign": when.amount_sign,
    }
    return "".join(
        f"when.{name} = {toml_string(value)}\n"
        for name, value in fields.items()
        if value is not None
    )


def _group_text(group: CategoryGroup) -> str:
    """Spell the group as the `[group.<id>]` table `taxonomy.toml` gains."""
    return (
        f"[group.{group.group_id}]\n"
        f"name = {toml_string(group.name)}\n"
        f"direction = {toml_string(group.direction)}\n"
    )


def _category_text(category: Category) -> str:
    """Spell the category as the `[category.<id>]` table `taxonomy.toml` gains."""
    return (
        f"[category.{category.category_id}]\n"
        f"name = {toml_string(category.name)}\n"
        f"group = {toml_string(category.group_id)}\n"
    )


def _then_text(then: AssignCategory | ClaimTransfer) -> str:
    """Spell the rule's outcome as `rules.toml` does."""
    if isinstance(then, ClaimTransfer):
        return "then.transfer_claim = true\n"
    return f"then.category = {toml_string(then.category_id)}\n"


@dataclass(frozen=True)
class Change:
    """A sorted transaction a draft would move: where it stands, and would."""

    transaction: SortTransaction
    now: str
    after: str
    # The rules that sort it now and would after: the winner, or the ties.
    now_rules: tuple[str, ...] = ()
    after_rules: tuple[str, ...] = ()


@dataclass(frozen=True)
class Impact:
    """What a draft would do, measured against the current publication.

    `changed` holds the sorted transactions outside the group it would move.
    """

    sorted_in_group: int
    group_size: int
    changed: tuple[Change, ...] = ()
    # How many of the group stay unknown, by the reason in plain words.
    still_unknown: Mapping[str, int] = field(
        default_factory=lambda: MappingProxyType({})
    )


# Why classification leaves a transaction unknown, in the person's words.
REASONS: Mapping[ClassificationReviewKind, str] = MappingProxyType(
    {
        "unclassified": "no rule matches its text",
        "rule-conflict": "rules of the same priority file it differently",
        "sign-mismatch": "its amount is 0.00, neither money in nor out",
        "ambiguous-transfer": "it could pair with more than one transfer",
        "unmatched-transfer": "it is claimed as a transfer with no other leg",
        "decision-not-applicable": "a decision about it no longer applies",
    }
)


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
    return category_drafts(profile, [(group, category_id)])[0]


def transfer_draft(profile: Profile, group: Group) -> Draft:
    """Draft the rule that claims the group's texts as one side of a transfer.

    A claim sorts nothing until its other side is imported and paired.
    """
    taken = read_household_inputs(profile).configuration.rules
    return _draft(group, ClaimTransfer(), taken)


class UnknownGroupError(ValueError):
    """An answer named a category group `taxonomy.toml` does not declare."""

    def __init__(self, group_id: str) -> None:
        """Name the missing group."""
        super().__init__(f"taxonomy.toml has no group {toml_string(group_id)}")


def new_category_draft(
    profile: Profile,
    group: Group,
    name: str,
    group_id: str,
    new_group: CategoryGroup | None = None,
) -> Draft:
    """Draft a new category in `group_id` and the rule that files the group in it.

    The category's ID is the name's slug, suffixed past the IDs the taxonomy
    already holds. `new_group`, when given, is the group `group_id` names,
    added with the category.
    """
    configuration = read_household_inputs(profile).configuration
    taxonomy = configuration.taxonomy
    fits = (
        group_id in taxonomy.groups
        if new_group is None
        else group_id not in taxonomy.groups and new_group.group_id == group_id
    )
    if not fits:
        raise UnknownGroupError(group_id)
    wanted = slug(name)
    category_id, number = wanted, 2
    while category_id in taxonomy.categories:
        category_id, number = f"{wanted}-{number}", number + 1
    draft = _draft(group, AssignCategory(category_id), configuration.rules)
    return replace(
        draft,
        new_category=Category(category_id, name, group_id),
        new_group=new_group,
    )


def category_drafts(
    profile: Profile, answers: Iterable[tuple[Group, str]]
) -> tuple[Draft, ...]:
    """Draft one rule for each group and the category it is answered with.

    Each ID is suffixed past those `rules.toml` holds and those drafted before
    it, so the drafts can be saved together.
    """
    configuration = read_household_inputs(profile).configuration
    taken = set(configuration.rules)
    drafts: list[Draft] = []
    for group, category_id in answers:
        if category_id not in configuration.taxonomy.categories:
            raise UnknownCategoryError(category_id)
        drafts.append(_draft(group, AssignCategory(category_id), taken))
        taken.add(drafts[-1].rule_id)
    return tuple(drafts)


def transfer_drafts(profile: Profile, chosen: Iterable[Group]) -> tuple[Draft, ...]:
    """Draft a transfer claim for each group, under IDs that do not collide."""
    taken = set(read_household_inputs(profile).configuration.rules)
    drafts: list[Draft] = []
    for group in chosen:
        drafts.append(_draft(group, ClaimTransfer(), taken))
        taken.add(drafts[-1].rule_id)
    return tuple(drafts)


def _draft(
    group: Group, then: AssignCategory | ClaimTransfer, taken: Collection[str]
) -> Draft:
    """Draft the group's rule under an ID that none of `taken` holds."""
    wanted = f"r-sort-{slug(group.name)}"
    rule_id, number = wanted, 2
    while rule_id in taken:
        rule_id, number = f"{wanted}-{number}", number + 1
    return Draft(
        group, rule_id, RuleConditions(description_contains=(group.name,)), then
    )


@dataclass(frozen=True)
class _Published:
    """The current publication's transactions and their accounts' currencies."""

    transactions: tuple[GoldTransaction, ...]
    currencies: Mapping[str, str]


def _standing(
    transactions: Iterable[GoldTransaction],
    allocations: Iterable[GoldCategoryAllocation],
) -> dict[str, str]:
    """Say where each transaction stands: its category, or else its type."""
    categories = {a.transaction_id: a.category_id for a in allocations}
    return {
        t.transaction_id: categories.get(t.transaction_id, t.transaction_type)
        for t in transactions
    }


def _published(profile: Profile) -> _Published:
    """Read the current publication's transactions and currencies."""
    with GoldStore(profile, read_only=True) as store:
        publication = store.current()
        if publication is None:
            raise NothingPublishedError
        gold = store.open(publication.publication_id)
        transactions = tuple(
            gold.transactions(start_date=date.min, end_date=date.max, account_ids=None)
        )
        currencies = {a.account_id: a.currency for a in gold.accounts()}
    return _Published(transactions, currencies)


def measure(profile: Profile, drafts: Sequence[Draft]) -> Impact:
    """Classify the current publication again with the drafts' rules added.

    The drafts' groups are measured as one. A change is a transaction
    outside them that is sorted without the drafts and would stand otherwise
    with them. Both sides read the same inputs, so an edit not yet published
    shows on neither, and an unknown the drafts also sort is no change.
    """
    household = read_household_inputs(profile)
    configuration = household.configuration
    rules = MappingProxyType(
        {**configuration.rules, **{d.rule.rule_id: d.rule for d in drafts}}
    )
    taxonomy = configuration.taxonomy
    added = {
        d.new_category.category_id: d.new_category for d in drafts if d.new_category
    }
    groups = {d.new_group.group_id: d.new_group for d in drafts if d.new_group}
    taxonomy = replace(
        taxonomy,
        groups=MappingProxyType({**taxonomy.groups, **groups}),
        categories=MappingProxyType({**taxonomy.categories, **added}),
    )
    with SilverStore(profile, read_only=True) as silver:
        facts = silver.read().transactions
    published = _published(profile)
    before = classify(published.transactions, facts, configuration, household.log.gold)
    now = _standing(before.transactions, before.allocations)
    now_rules = {
        t.transaction_id: t.classification.rule_ids for t in before.transactions
    }
    classified = classify(
        published.transactions,
        facts,
        replace(configuration, rules=rules, taxonomy=taxonomy),
        household.log.gold,
    )
    after = _standing(classified.transactions, classified.allocations)
    after_rules = {
        t.transaction_id: t.classification.rule_ids for t in classified.transactions
    }
    in_group = {t.transaction_id for d in drafts for t in d.group.transactions}
    changed = tuple(
        Change(
            _shown(t, published.currencies),
            now[t.transaction_id],
            after[t.transaction_id],
            now_rules[t.transaction_id],
            after_rules[t.transaction_id],
        )
        for t in published.transactions
        if t.transaction_id not in in_group
        and now[t.transaction_id] != "unknown"
        and after[t.transaction_id] != now[t.transaction_id]
    )
    return Impact(
        sorted_in_group=sum(after[tid] != "unknown" for tid in in_group),
        group_size=len(in_group),
        changed=changed,
        still_unknown=_reasons(classified.review_items, in_group),
    )


def _reasons(
    items: Iterable[ClassificationReviewItem], in_group: Collection[str]
) -> Mapping[str, int]:
    """Count the group's transactions each review reason leaves unknown."""
    counts: Counter[str] = Counter()
    for item in items:
        counts[REASONS[item.kind]] += sum(t in in_group for t in item.transaction_ids)
    return MappingProxyType({reason: n for reason, n in counts.items() if n})


def _shown(
    transaction: GoldTransaction, currencies: Mapping[str, str]
) -> SortTransaction:
    """Return the transaction as sorting shows it."""
    return SortTransaction(
        transaction_id=transaction.transaction_id,
        account_id=transaction.account_id,
        transaction_date=transaction.transaction_date,
        amount=transaction.amount,
        currency=currencies[transaction.account_id],
        description=transaction.description,
    )


def require_saving_allowed(profile: Profile) -> None:
    """Refuse now what would stop the first save after its publish.

    Production backs up after every save, so a backup that is not allowed is
    refused before the first question, not after an answer is published.
    """
    if profile.name == PRODUCTION_PROFILE_NAME:
        require_backup_allowed(profile)


class SavedWithoutBackupError(Exception):
    """The answer is published, but no backup set followed it."""

    def __init__(self, reason: Exception) -> None:
        """Say what was done, what was not, and what to run."""
        super().__init__(
            "the answer is saved and published, but no backup set could be "
            f"written after it: {reason}. Put that right, then run `budget backup`"
        )


@dataclass(frozen=True)
class Saved:
    """What one save published, and the backup set production wrote after it."""

    rebuild: GoldRebuild
    backup: BackupSet | None
    # Each input file it wrote: its bytes before, and after.
    written: Mapping[str, tuple[bytes, bytes]] = MappingProxyType({})


def matching_rules(profile: Profile, draft: Draft) -> tuple[Rule, ...]:
    """Return the rules that match any transaction the draft matches.

    Highest priority first, so the owner sees what the draft would have to
    go above, or stay below.
    """
    rules = load_configuration(profile).rules
    with SilverStore(profile, read_only=True) as silver:
        facts = silver.read().transactions
    covered = [t for t in facts if matches(draft.when, t)]
    found = [
        rule
        for rule in rules.values()
        if rule.rule_id != draft.rule_id and any(matches(rule.when, t) for t in covered)
    ]
    return tuple(sorted(found, key=lambda rule: -rule.priority))


class ImpactChangedError(Exception):
    """Another command changed what the draft would do since it was shown."""

    def __init__(self) -> None:
        """Say that nothing was written."""
        super().__init__("What it does changed before it was saved, so nothing was.")


def save(profile: Profile, drafts: Sequence[Draft], *, shown: Impact) -> Saved:
    """Append the drafts' rules to `rules.toml` and publish Gold from them.

    `shown` is what the person saw the drafts do. It is measured again under
    the writer lock, and drafts that would now do something else are not
    written. If anything stops the publish, Ctrl+C included, `rules.toml`
    gets its old text back, so the file and Gold never disagree about the
    answer. Production then writes a backup set; one that fails leaves the
    answer published and says so.
    """
    added = "\n".join(draft.text for draft in drafts)

    def unchanged(checked: Profile) -> None:
        if measure(checked, drafts) != shown:
            raise ImpactChangedError

    def append(text: str) -> str:
        separator = "\n" if text.endswith("\n") else "\n\n"
        return f"{text}{separator}{added}"

    categories = "\n".join(
        _group_text(d.new_group) + "\n" + _category_text(d.new_category)
        if d.new_group
        else _category_text(d.new_category)
        for d in drafts
        if d.new_category
    )

    def add_categories(text: str) -> str:
        separator = "\n" if text.endswith("\n") else "\n\n"
        return f"{text}{separator}{categories}"

    edits = {RULES_FILE_NAME: append}
    if categories:
        edits[TAXONOMY_FILE_NAME] = add_categories
    return publish_inputs(profile, edits, check=unchanged)


def publish_inputs(
    profile: Profile,
    edits: Mapping[str, Callable[[str], str]],
    *,
    check: Callable[[Profile], None] = lambda _: None,
) -> Saved:
    """Rewrite each named input file with its edit and publish Gold from them.

    Under the writer lock, `check` may refuse first. If anything stops the
    publish, Ctrl+C included, every file gets its old text back. Production
    then writes a backup set; one that fails leaves the answer published and
    says so.
    """
    with writer_lock(profile) as lock:
        require_committed_code(lock.profile)
        require_stores(lock.profile)
        check(lock.profile)
        rebuilt, written = _publish_with(lock, edits)
        if lock.profile.name != PRODUCTION_PROFILE_NAME:
            return Saved(rebuilt, None, written)
        try:
            return Saved(rebuilt, back_up(lock, now=datetime.now(UTC)), written)
        except BACKUP_FAILURES as error:
            raise SavedWithoutBackupError(error) from None


def _publish_with(
    lock: WriterLock, edits: Mapping[str, Callable[[str], str]]
) -> tuple[GoldRebuild, Mapping[str, tuple[bytes, bytes]]]:
    """Write the edited files and publish, or put every file back.

    Return the rebuild and each file's bytes before and after.
    """
    before = {name: lock.profile.input_file(name).read_bytes() for name in edits}
    after: dict[str, bytes] = {}
    try:
        for name, edit in edits.items():
            after[name] = edit(before[name].decode("utf-8")).encode()
            replace_file(lock.profile.input_file(name), after[name])
        inputs = read_household_inputs(lock.profile)
        rebuilt = rebuild_from_gold(lock, now=datetime.now(UTC), inputs=inputs)
    except BaseException:
        for name, content in before.items():
            replace_file(lock.profile.input_file(name), content)
        raise
    return rebuilt, MappingProxyType({n: (before[n], after[n]) for n in edits})


class ChangedSinceSavedError(Exception):
    """An input file changed after the answer was saved, so undo left it be."""

    def __init__(self, name: str) -> None:
        """Name the file, and say nothing was written."""
        super().__init__(
            f"{name} changed since that answer was saved, so it was not taken back"
        )


def undo(profile: Profile, saved: Saved) -> Saved:
    """Give every file the save wrote its old text back, and publish Gold.

    A file that changed since the save is refused, with nothing written.
    """
    restored = {name: _restore(before) for name, (before, _) in saved.written.items()}

    def untouched(checked: Profile) -> None:
        for name, (_, after) in saved.written.items():
            if checked.input_file(name).read_bytes() != after:
                raise ChangedSinceSavedError(name)

    return publish_inputs(profile, restored, check=untouched)


def _restore(before: bytes) -> Callable[[str], str]:
    """Return an edit that gives a file the text it had before."""
    return lambda _: before.decode("utf-8")


def replace_file(path: Path, content: bytes) -> None:
    """Write `content` beside `path`, then put it in its place in one step."""
    written = path.with_name(f"{path.name}.sorting")
    written.write_bytes(content)
    written.replace(path)
