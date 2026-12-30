# Copyright 2026 Therkel
"""Parse a full-context diff into each file's two versions and changed lines."""

import re
from dataclasses import dataclass, field


class NotFullContextError(ValueError):
    """The diff shows only part of a file, so docstrings can't be found."""


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class FileChange:
    """One file in the diff: its paths, both versions and its changed lines."""

    old_path: str | None = None
    new_path: str | None = None
    old_lines: list[str] = field(default_factory=list)
    new_lines: list[str] = field(default_factory=list)
    added: list[int] = field(default_factory=list)
    deleted: list[int] = field(default_factory=list)
    hunks: int = 0

    def old_source(self) -> bytes:
        """Return the file as it was before the change."""
        return _source(self.old_lines)

    def new_source(self) -> bytes:
        """Return the file as it is after the change."""
        return _source(self.new_lines)


def parse_diff(text: str) -> list[FileChange]:
    """Return every file in a full-context diff with its changed line numbers."""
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


def _source(lines: list[str]) -> bytes:
    """Join a version's lines back into the file's bytes."""
    return "".join(f"{line}\n" for line in lines).encode("utf-8", "surrogateescape")


def _path(header: str) -> str | None:
    """Return the path in a ``---`` or ``+++`` header, or None for /dev/null."""
    # Git ends the header with a tab when the path holds a space.
    name = header[4:].removesuffix("\t")
    if name == "/dev/null":
        return None
    return name[2:]


def _read_hunk(lines: list[str], start: int, change: FileChange) -> int:
    """Record one hunk's lines and changed line numbers; return the next index."""
    match = HUNK.match(lines[start])
    if match is None:
        return start + 1
    _check_full_context(match, change)
    old_count, new_count = int(match[2] or "1"), int(match[4] or "1")
    index = start + 1
    while (old_count or new_count) and index < len(lines):
        line = lines[index]
        marker, text = line[:1], line[1:]
        if marker in {" ", "-"}:
            change.old_lines.append(text)
            old_count -= 1
        if marker in {" ", "+"}:
            change.new_lines.append(text)
            new_count -= 1
        if marker == "-":
            change.deleted.append(len(change.old_lines))
        elif marker == "+":
            change.added.append(len(change.new_lines))
        index += 1
    return index


def _check_full_context(match: re.Match[str], change: FileChange) -> None:
    """Refuse a hunk that a full-context diff could not hold."""
    # A full-context diff shows each file as one hunk from its first line.
    change.hunks += 1
    if change.hunks > 1 or int(match[1]) > 1 or int(match[3]) > 1:
        raise NotFullContextError(change.new_path or change.old_path)
