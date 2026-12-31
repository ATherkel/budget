# Copyright 2026 Therkel
"""Read the publication and the source facts available to rules."""

from dataclasses import dataclass
from datetime import date
from tempfile import TemporaryFile

from budget.analytics import NothingPublishedError
from budget.backups import require_backup_allowed
from budget.checking import check
from budget.codeversion import require_committed_code
from budget.gold.models import ClassificationReviewItem, GoldTransaction
from budget.gold.store import GoldStore
from budget.locking import writer_lock
from budget.profiles import PRODUCTION_PROFILE_NAME, Profile
from budget.rebuilding import HouseholdInputs, gold_recipe, read_household_inputs
from budget.restoring import require_no_unfinished_restore
from budget.silver import SilverStore, Transaction


class SortRefusedError(RuntimeError):
    """Sorting cannot safely apply an answer."""


@dataclass
class State:
    """Facts belonging to the current publication."""

    categories: dict[str, str]
    reviews: dict[str, str]
    files: dict[str, bytes]
    publication: int
    profile: Profile
    inputs: HouseholdInputs
    rows: tuple[Transaction, ...]
    gold: dict[str, GoldTransaction]


def read_state(profile: Profile) -> State:
    """Load current Gold and the Silver bank labels."""
    with writer_lock(profile):
        return locked_state(profile)


def locked_state(profile: Profile) -> State:
    """Accept only a publication built from the same household inputs."""
    preflight(profile)
    require_no_unfinished_restore(profile)
    findings = check(profile)
    if findings.problems or findings.mismatches:
        raise SortRefusedError(" ".join((*findings.problems, *findings.mismatches)))
    inputs = read_household_inputs(profile)
    with GoldStore(profile, read_only=True) as store:
        current = store.current()
        if current is None:
            raise NothingPublishedError
        recipe = store.recipe(current.publication_id)
        gold = store.open(current.publication_id)
        categories = {
            a.transaction_id: a.category_id
            for a in gold.category_allocations(start_date=date.min, end_date=date.max)
        }
        reviews = review_kinds(store.reviews(current.publication_id).items)
        rows = gold.transactions(start_date=date.min, end_date=date.max)
    with SilverStore(profile, read_only=True) as silver:
        build = silver.read_build()
    facts = build.result.transactions
    if build.provenance is None or recipe != gold_recipe(
        profile, build.provenance, inputs
    ):
        message = (
            "Inputs and current Gold disagree. Run budget check and "
            "budget rebuild before sorting."
        )
        raise SortRefusedError(message)
    files = {
        name: profile.input_file(name).read_bytes()
        for name in ("rules.toml", "taxonomy.toml", "accounts.toml")
    }
    return State(
        categories,
        reviews,
        files,
        current.publication_id,
        profile,
        inputs,
        tuple(facts),
        {row.transaction_id: row for row in rows},
    )


def preflight(profile: Profile) -> None:
    """Check that production can back up a publication before any questions."""
    require_committed_code(profile)
    if profile.name == PRODUCTION_PROFILE_NAME:
        require_backup_allowed(profile)
        for folder in (profile.backup_path("."), profile.backup_staging):
            try:
                folder.mkdir(parents=True, exist_ok=True)
                with TemporaryFile(dir=folder) as probe:
                    probe.write(b"backup")
                    probe.flush()
            except OSError as error:
                message = (
                    "Cannot write a production backup. Repair the backup folders first."
                )
                raise SortRefusedError(message) from error


def review_kinds(items: tuple[ClassificationReviewItem, ...]) -> dict[str, str]:
    """Only classification issues describe the row's current outcome."""
    return {
        tid: item.kind
        for item in items
        if item.kind != "decision-not-applicable"
        for tid in item.transaction_ids
    }
