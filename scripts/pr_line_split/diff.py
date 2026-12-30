# Copyright 2026 Therkel
"""Parse a full-context diff into each file's two versions and changed lines."""

import re
from dataclasses import dataclass, field


class NotFullContextError(ValueError):
    """The diff shows only part of a file, so its docstrings can't be found.

    The message is the file's path.
    """


class NoPrefixError(ValueError):
    """A path in the diff lacks git's ``a/`` or ``b/``, so it can't be read.

    The message is the header line.
    """


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class FileChange:
    """One file in the diff: its paths, both versions and its changed lines.

    Attributes:
        old_path: The path before the change, or None for a new file.
        new_path: The path after the change, or None for a deleted file.
        old_lines: Every line of the file before the change.
        new_lines: Every line of the file after the change.
        added: The 1-based numbers in ``new_lines`` of the added lines.
        deleted: The 1-based numbers in ``old_lines`` of the deleted lines.
        hunks: How many hunks the file has. A full-context diff has one.

    """

    old_path: str | None = None
    new_path: str | None = None
    old_lines: list[str] = field(default_factory=list)
    new_lines: list[str] = field(default_factory=list)
    added: list[int] = field(default_factory=list)
    deleted: list[int] = field(default_factory=list)
    hunks: int = 0

    def old_source(self) -> bytes:
        """Return the file as it was before the change.

        Returns:
            The old version's bytes, as git stored them.

        """
        return _source(self.old_lines)

    def new_source(self) -> bytes:
        """Return the file as it is after the change.

        Returns:
            The new version's bytes, as git stored them.

        """
        return _source(self.new_lines)


def parse_diff(text: str) -> list[FileChange]:
    """Return every file in a full-context diff with its changed line numbers.

    Args:
        text: The output of ``git diff -U999999 --find-renames BASE...HEAD``.

    Returns:
        One FileChange per file. A binary file or a pure rename has no lines.

    Raises:
        NotFullContextError: A file has more than one hunk, or a hunk that
            doesn't start at its first line.

    """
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
    """Join a version's lines back into the file's bytes.

    Args:
        lines: The lines without their newlines.

    Returns:
        The bytes, with any byte that wasn't UTF-8 restored.

    """
    return "".join(f"{line}\n" for line in lines).encode("utf-8", "surrogateescape")


def _path(header: str) -> str | None:
    """Return the path in a ``---`` or ``+++`` header.

    Args:
        header: The header line, such as ``"+++ b/src/budget/cli.py"``.

    Returns:
        The path without git's ``a/`` or ``b/``, or None for ``/dev/null``.

    Raises:
        NoPrefixError: The path doesn't start with ``a/`` or ``b/``, such as
            under ``diff.noprefix``.

    Example:
        >>> _path("+++ b/src/budget/cli.py")
        'src/budget/cli.py'

    """
    # Git ends the header with a tab when the path holds a space.
    name = header[4:].removesuffix("\t")
    if name == "/dev/null":
        return None
    # Git quotes a path that holds unusual characters, such as
    # "b/caf\303\251.py". Its escapes stay; only the extension and folder matter.
    if name.startswith('"') and name.endswith('"'):
        name = name[1:-1]
    if not name.startswith(("a/", "b/")):
        raise NoPrefixError(header)
    return name[2:]


def _read_hunk(lines: list[str], start: int, change: FileChange) -> int:
    """Record one hunk's lines and changed line numbers.

    Args:
        lines: Every line of the diff.
        start: The index of the hunk's ``@@`` line.
        change: The file the hunk belongs to; it gets the lines.

    Returns:
        The index of the first line after the hunk.

    Raises:
        NotFullContextError: This is the file's second hunk, or it doesn't
            start at the file's first line.

    """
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
    """Refuse a hunk that a full-context diff could not hold.

    Args:
        match: The hunk's ``@@`` line, matched by ``HUNK``.
        change: The file the hunk belongs to; its hunk count goes up by one.

    Raises:
        NotFullContextError: This is the file's second hunk, or it doesn't
            start at the file's first line.

    """
    # A full-context diff shows each file as one hunk from its first line.
    change.hunks += 1
    if change.hunks > 1 or int(match[1]) > 1 or int(match[3]) > 1:
        raise NotFullContextError(change.new_path or change.old_path)
