# Copyright 2026 Therkel
"""Save an answer's input files under the writer lock, checked, then publish them."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from budget import checking
from budget.backups import BACKUP_FAILURES, back_up, require_backup_allowed
from budget.codeversion import require_committed_code
from budget.gold.store import GoldStore
from budget.locking import WriterLock, writer_lock
from budget.profiles import PRODUCTION_PROFILE_NAME, Profile
from budget.rebuilding import GoldRebuild, rebuild_from_gold
from budget.sorting.reports import progress, say

type Replacements = Mapping[Path, str]
# Each file's exact bytes, or `None` for a file that is not there.
type Contents = Mapping[Path, bytes | None]


@dataclass(frozen=True)
class Saved:
    """What one save changed: each file's contents before it and after it."""

    before: Contents
    after: Contents


class SortedWithoutBackupError(Exception):
    """The answer is published, but no backup set followed it."""

    def __init__(self, reason: Exception) -> None:
        """Say what was done, what was not, and what to run."""
        super().__init__(
            "the answer was published, but no backup set could be written after "
            f"it: {reason}. Put that right, then run `budget backup`"
        )


class InputNotWrittenError(Exception):
    """An input file could not be written; the files written before it are put back."""

    def __init__(self, path: Path, error: OSError) -> None:
        """Name the file and the operating system's reason."""
        reason = error.strerror or type(error).__name__
        self.failure = f"{path} could not be written: {reason}"
        super().__init__(f"{self.failure}; nothing was written")


class PartlyWrittenError(Exception):
    """An answer was not published, and a file it changed could not be put back."""

    def __init__(self, left: Sequence[Path], failure: str) -> None:
        """Say why the answer stopped, which files may hold part of it, and how."""
        super().__init__(
            f"{failure}; {', '.join(map(str, left))} could not be put back, so it "
            "may hold part of the answer, though nothing was published: undo that "
            "part by hand, then run `budget check`"
        )


class PublishedThenFailedError(Exception):
    """Gold published the answer, then something after the commit failed."""

    def __init__(
        self,
        publication_id: int,
        error: BaseException,
        backup_failure: Exception | None = None,
    ) -> None:
        """Say the answer stands, what failed after it, and any backup it lacks.

        A backup that failed too is named last, with the command that writes
        the set, so neither failure hides the other.
        """
        said = "interrupted" if isinstance(error, KeyboardInterrupt) else str(error)
        reason = "; ".join([said, *getattr(error, "__notes__", ())])
        message = (
            f"the answer was published as publication {publication_id}, and its "
            f"rule is kept, but then: {reason}. Put that right before the next "
            "command"
        )
        if backup_failure is not None:
            message += (
                f". No backup set could be written either: {backup_failure}. "
                "Put that right, then run `budget backup`"
            )
        super().__init__(message)


def save(
    profile: Profile, replacements: Callable[[], Replacements | Contents | None]
) -> Saved | None:
    """Write the files `replacements` returns, then publish them, all under the lock.

    Returns what was written, or `None` when nothing was. Contents in bytes
    are written exactly, and `None` removes the file: an undo puts back what
    a save replaced. `replacements` is called once the lock is held, so it
    reads the inputs no other command can change before they are replaced;
    it returns `None` to write nothing, when what it reads is not what was
    confirmed. A refusal from `check` is shown with every problem it names,
    and the files are put back, so the same group is asked again. Any other
    refusal before Gold is published puts the files back too, then ends the
    conversation with it.
    A failure or interrupt after Gold published keeps the files, which match
    the publication, backs them up in production and says what failed.
    """
    production = profile.name == PRODUCTION_PROFILE_NAME
    with writer_lock(profile) as lock:
        # What `back_up` would refuse after the writes is refused before them,
        # and so is code changed while the answer was typed.
        if production:
            require_committed_code(profile)
            require_backup_allowed(profile)
        writes = replacements()
        if writes is None:
            return None
        # Only this lock's holder moves the pointer, so a pointer that moved
        # since here says Gold published, whatever failed after.
        current = _current_publication(profile)
        # Each file about to be written, with what it held.
        before: dict[Path, bytes | None] = {}
        try:
            rebuilt = _publish_checked(lock, writes, before)
        except BaseException as error:
            _recover(lock, error, current, before)
            raise
        if rebuilt is None:
            _put_back(before, "check refused the answer")
            say("Nothing was written.")
            say("")
            return None
        # Every production write is followed by a set covering it, as for
        # `budget rebuild`.
        if production and rebuilt.published:
            failure = _back_up(lock)
            if failure is not None:
                raise SortedWithoutBackupError(failure)
    say(progress(profile))
    say("")
    return Saved(before=before, after=_contents(writes))


def undo(profile: Profile, journal: list[Saved]) -> None:
    """Put back what the latest save in `journal` replaced, and publish that."""
    if not journal:
        say("No answer saved this session is left to undo.")
        return
    latest = journal[-1]

    def restored() -> Contents | None:
        """Return what the save replaced, unless a file has changed since."""
        for path, content in latest.after.items():
            if (path.read_bytes() if path.exists() else None) != content:
                say(f"{path} changed since that answer was saved: nothing was undone.")
                return None
        return latest.before

    if save(profile, restored) is not None:
        journal.pop()


def _write(path: Path, content: str | bytes | None) -> None:
    """Write text in UTF-8, bytes exactly, or remove the file for `None`."""
    if content is None:
        path.unlink(missing_ok=True)
    elif isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8", newline="\n")


def _contents(replaced: Replacements | Contents) -> Contents:
    """Each file's exact new bytes: text is written as UTF-8, its lines unchanged."""
    return {
        path: text.encode("utf-8") if isinstance(text, str) else text
        for path, text in replaced.items()
    }


def _recover(
    lock: WriterLock,
    error: BaseException,
    current: int | None,
    before: Mapping[Path, bytes | None],
) -> None:
    """Handle a failure while saving, by whether Gold published before it.

    Published: the files match the publication, so they stay, production
    backs them up as after any publication, and `PublishedThenFailedError`
    says so. Not published: the files are put back, and the caller re-raises.
    """
    published = _current_publication(lock.profile)
    if published is not None and published != current:
        production = lock.profile.name == PRODUCTION_PROFILE_NAME
        backup_failure = _back_up(lock) if production else None
        raise PublishedThenFailedError(published, error, backup_failure) from error
    failure = error.failure if isinstance(error, InputNotWrittenError) else str(error)
    _put_back(before, failure)
    say("Nothing was written.")


def _back_up(lock: WriterLock) -> Exception | None:
    """Write production's backup set and say so, or return why it could not be."""
    try:
        written = back_up(lock, now=datetime.now(UTC))
    except BACKUP_FAILURES as error:
        return error
    say(f"Backup   backup set {written.name} written")
    return None


def _current_publication(profile: Profile) -> int | None:
    """Return the current publication's ID, or `None` before any."""
    with GoldStore(profile, read_only=True) as gold:
        current = gold.current()
    return None if current is None else current.publication_id


def _publish_checked(
    lock: WriterLock,
    writes: Replacements | Contents,
    before: dict[Path, bytes | None],
) -> GoldRebuild | None:
    """Write the files and publish Gold from them, or name what `check` refuses.

    Each file is added to `before`, with what it held, as it is about to be
    written. Returns `None` after a refusal, which leaves the files written.
    """
    for path, content in writes.items():
        before[path] = path.read_bytes() if path.exists() else None
        try:
            _write(path, content)
        except OSError as error:
            raise InputNotWrittenError(path, error) from None
    found = checking.check(lock.profile)
    problems = (*found.problems, *found.mismatches)
    for problem in problems:
        say(problem)
    if problems:
        return None
    return rebuild_from_gold(lock, now=datetime.now(UTC))


def _put_back(before: Mapping[Path, bytes | None], failure: str) -> None:
    """Return each file to what it held, removing one that did not exist.

    A file that still holds it, as one whose write was refused does, is left.
    Every file that cannot be put back is named, with `failure`, the reason
    the answer stopped.
    """
    left: list[Path] = []
    for path, content in before.items():
        try:
            if (path.read_bytes() if path.exists() else None) == content:
                continue
            if content is None:
                path.unlink()
            else:
                path.write_bytes(content)
        except OSError:
            left.append(path)
    if left:
        raise PartlyWrittenError(left, failure)
