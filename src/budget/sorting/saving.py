# Copyright 2026 Therkel
"""Save an answer's input files under the writer lock, checked, then publish them."""

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from budget import checking
from budget.backups import BACKUP_FAILURES, back_up, require_backup_allowed
from budget.locking import WriterLock, writer_lock
from budget.profiles import PRODUCTION_PROFILE_NAME, Profile
from budget.rebuilding import GoldRebuild, rebuild_from_gold
from budget.sorting.reports import progress, say

type Replacements = Mapping[Path, str]


class SortedWithoutBackupError(Exception):
    """The answer is published, but no backup set followed it."""

    def __init__(self, reason: Exception) -> None:
        """Say what was done, what was not, and what to run."""
        super().__init__(
            "the answer was published, but no backup set could be written after "
            f"it: {reason}. Put that right, then run `budget backup`"
        )


def save(profile: Profile, replacements: Callable[[], Replacements]) -> None:
    """Write the files `replacements` returns, then publish them, all under the lock.

    `replacements` is called once the lock is held, so it reads the inputs
    no other command can change before they are replaced. A refusal from
    `check` is shown with every problem it names, and the files are put back,
    so the same group is asked again. Any other refusal before Gold is
    published puts the files back too, then ends the conversation with it.
    """
    production = profile.name == PRODUCTION_PROFILE_NAME
    with writer_lock(profile) as lock:
        # What `back_up` would refuse after the writes is refused before them.
        if production:
            require_backup_allowed(profile)
        writes = replacements()
        before = {path: path.read_bytes() if path.exists() else None for path in writes}
        try:
            rebuilt = _publish_checked(lock, writes)
        except BaseException:
            _put_back(before)
            say("Nothing was written.")
            raise
        if rebuilt is None:
            _put_back(before)
            say("Nothing was written.")
            say("")
            return
        # Every production write is followed by a set covering it, as for
        # `budget rebuild`.
        if production and rebuilt.published:
            try:
                written = back_up(lock, now=datetime.now(UTC))
            except BACKUP_FAILURES as error:
                raise SortedWithoutBackupError(error) from None
            say(f"Backup   backup set {written.name} written")
    say(progress(profile))
    say("")


def _publish_checked(lock: WriterLock, writes: Replacements) -> GoldRebuild | None:
    """Write the files and publish Gold from them, or name what `check` refuses.

    Returns `None` after a refusal, which leaves the files written.
    """
    for path, text in writes.items():
        path.write_text(text, encoding="utf-8", newline="\n")
    found = checking.check(lock.profile)
    problems = (*found.problems, *found.mismatches)
    for problem in problems:
        say(problem)
    if problems:
        return None
    return rebuild_from_gold(lock, now=datetime.now(UTC))


def _put_back(before: Mapping[Path, bytes | None]) -> None:
    """Return each file to what it held, removing one that did not exist."""
    for path, content in before.items():
        if content is None:
            path.unlink()
        else:
            path.write_bytes(content)
