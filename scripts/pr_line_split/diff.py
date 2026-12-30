# Copyright 2026 Therkel
"""Read the pull request's diff from git and parse it into changed lines."""

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

# Fix every diff setting the parser relies on, whatever the caller's config.
DIFF_OPTIONS = (
    "-U0",
    "--inter-hunk-context=0",
    "--src-prefix=a/",
    "--dst-prefix=b/",
    "--no-relative",
    "--no-color",
    "--no-ext-diff",
    "--find-renames",
)


def merge_base(base: str, head: str) -> str:
    """Return the commit where HEAD branched off BASE."""
    return git("merge-base", "--end-of-options", base, head).decode().strip()


def diff(base: str, head: str) -> str:
    """Return ``git diff BASE...HEAD`` with no context lines."""
    output = git("diff", *DIFF_OPTIONS, "--end-of-options", f"{base}...{head}")
    return output.decode("utf-8", "replace")


def show(revision: str, path: str) -> bytes:
    """Return a file's contents at a revision."""
    return git("show", "--end-of-options", f"{revision}:{path}")


def short_sha(revision: str) -> str:
    """Return a revision's commit as a short SHA."""
    return git("rev-parse", "--short=7", "--end-of-options", revision).decode().strip()


def git(*args: str) -> bytes:
    """Return the raw output of a git command run in the current directory.

    Every caller puts ``--end-of-options`` before BASE and HEAD, so git reads
    them as revisions, never as options, whatever they start with.
    """
    # Pending owner approval: arguments come from this script and the BASE and
    # HEAD revisions, run without a shell, which the S603 rule checks.
    done = subprocess.run(  # noqa: S603
        [_git_executable(), "-c", "core.quotePath=false", *args],
        capture_output=True,
        check=True,
    )
    return done.stdout


def _git_executable() -> str:
    """Return the absolute path of the git on PATH, never one in this folder."""
    found = shutil.which("git")
    if found is None:
        message = "git is not on PATH"
        raise FileNotFoundError(message)
    return str(Path(found).resolve())


@dataclass
class FileChange:
    """The changed line numbers of one file in the diff."""

    old_path: str | None = None
    new_path: str | None = None
    added: list[int] = field(default_factory=list)
    deleted: list[int] = field(default_factory=list)


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_diff(text: str) -> list[FileChange]:
    """Return the changed line numbers of every file in a ``-U0`` diff."""
    changes: list[FileChange] = []
    # Split on newlines only: a line may hold other line-break characters.
    lines = text.split("\n")
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith("diff --git "):
            changes.append(FileChange())
        elif changes and line.startswith("--- "):
            changes[-1].old_path = _path(line)
        elif changes and line.startswith("+++ "):
            changes[-1].new_path = _path(line)
        elif changes and line.startswith("@@ "):
            index = _read_hunk(lines, index, changes[-1])
            continue
        index += 1
    return changes


def _path(header: str) -> str | None:
    """Return the path in a ``---`` or ``+++`` header, or None for /dev/null."""
    # Git ends the header with a tab when the path holds a space.
    name = header[4:].removesuffix("\t")
    if name == "/dev/null":
        return None
    return name[2:]


def _read_hunk(lines: list[str], start: int, change: FileChange) -> int:
    """Record one hunk's added and deleted line numbers; return the next index."""
    match = HUNK.match(lines[start])
    if match is None:
        return start + 1
    old_line, old_count = int(match[1]), int(match[2] or "1")
    new_line, new_count = int(match[3]), int(match[4] or "1")
    index = start + 1
    while (old_count or new_count) and index < len(lines):
        line = lines[index]
        if line.startswith("-"):
            change.deleted.append(old_line)
            old_line, old_count = old_line + 1, old_count - 1
        elif line.startswith("+"):
            change.added.append(new_line)
            new_line, new_count = new_line + 1, new_count - 1
        index += 1
    return index
