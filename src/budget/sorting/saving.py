# Copyright 2026 Therkel
"""Publish each confirmed answer under the household writer lock."""

import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from budget.backups import BACKUP_FAILURES, back_up
from budget.checking import check
from budget.durability import sync_folder
from budget.gold.store import GoldStore
from budget.locking import WriterLock, writer_lock
from budget.profiles import PRODUCTION_PROFILE_NAME
from budget.rebuilding import rebuild_from_gold
from budget.sorting.state import SortRefusedError, State, locked_state


class BackupInterrupted(KeyboardInterrupt):
    """The publication committed before Ctrl+C interrupted its backup."""


def replace_file(path: Path, data: bytes) -> None:
    """Replace one input only after its complete contents reach disk."""
    with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
        file.close()
        Path(file.name).replace(path)
        sync_folder(path.parent)


def require_original(state: State) -> None:
    """Only restore files if SQLite did not promote the answer."""
    with GoldStore(state.profile, read_only=True) as store:
        current = store.current()
    if current is None:
        raise OSError
    if current.publication_id != state.publication:
        message = (
            "Answer published. Backup unconfirmed. Run budget check and budget backup."
        )
        raise SortRefusedError(message)


def rollback(state: State, files: dict[str, bytes]) -> None:
    """Restore touched inputs only when Gold did not commit."""
    try:
        require_original(state)
        for name, data in files.items():
            path = state.profile.input_file(name)
            if data != state.files[name] and path.read_bytes() == data:
                replace_file(path, state.files[name])
    except (OSError, sqlite3.Error) as error:
        message = "Cannot verify recovery. Restore inputs from the last good backup."
        raise SortRefusedError(message) from error


def validate(lock: WriterLock) -> None:
    """Run the same input and decision checks as budget check."""
    findings = check(lock.profile)
    if findings.problems or findings.mismatches:
        raise SortRefusedError(" ".join((*findings.problems, *findings.mismatches)))


def publish(lock: WriterLock, state: State, files: dict[str, bytes]) -> None:
    """Check proposed inputs and recover if publication fails."""
    try:
        for name, data in files.items():
            if data != state.files[name]:
                replace_file(lock.profile.input_file(name), data)
        validate(lock)
        rebuild_from_gold(lock, now=datetime.now(UTC))
    except (Exception, KeyboardInterrupt) as error:
        rollback(state, files)
        if isinstance(error, KeyboardInterrupt):
            raise
        message = (
            f"Publication failed. Original inputs restored. Run budget check. {error}"
        )
        raise SortRefusedError(message) from error


def save(state: State, files: dict[str, bytes], *, undo: bool = False) -> State | None:
    """Return a refreshed snapshot on a race and never prompt under lock."""
    with writer_lock(state.profile) as lock:
        if undo:
            try:
                if any(
                    lock.profile.input_file(k).read_bytes() != v
                    for k, v in state.files.items()
                ):
                    return state
            except OSError:
                return state
        fresh = locked_state(lock.profile)
        if fresh != state:
            return fresh
        publish(lock, state, files)
        if lock.profile.name == PRODUCTION_PROFILE_NAME:
            try:
                back_up(lock, now=datetime.now(UTC))
            except KeyboardInterrupt as error:
                raise BackupInterrupted from error
            except BACKUP_FAILURES as error:
                message = (
                    "Answer published. Backup failed. "
                    "Fix the backup destination and run budget backup."
                )
                raise SortRefusedError(message) from error
    return None
