# Copyright 2026 Therkel
"""Decide which row and file type each changed line belongs to."""

import ast
from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from scripts.pr_line_split.diff import diff, merge_base, parse_diff, show
from scripts.pr_line_split.settings import FILE_TYPES, TESTS_FOLDER, Row


@dataclass
class Tally:
    """Added and deleted line counts, keyed by row and file type."""

    added: Counter[tuple[str, str]] = field(default_factory=Counter)
    deleted: Counter[tuple[str, str]] = field(default_factory=Counter)

    def row(self, row: str) -> tuple[int, int]:
        """Return a row's added and deleted lines over all its file types."""
        added = sum(n for (name, _), n in self.added.items() if name == row)
        deleted = sum(n for (name, _), n in self.deleted.items() if name == row)
        return added, deleted

    def kinds(self, row: str) -> list[tuple[str, int, int]]:
        """Return a row's file types with their lines, the most changed first."""
        names = {kind for (name, kind) in [*self.added, *self.deleted] if name == row}
        found = [
            (kind, self.added[row, kind], self.deleted[row, kind]) for kind in names
        ]
        return sorted(found, key=lambda item: (-item[1] - item[2], item[0].casefold()))


def count_lines(base: str, head: str) -> Tally:
    """Count the added and deleted lines of ``base...head`` per row and file type.

    Added lines are judged against HEAD's version of a file, deleted lines
    against the version where HEAD branched off BASE.
    """
    tally = Tally()
    fork = merge_base(base, head)
    for change in parse_diff(diff(base, head)):
        tally.added += _count_side(change.new_path, head, change.added)
        tally.deleted += _count_side(change.old_path, fork, change.deleted)
    return tally


def _count_side(
    path: str | None, revision: str, numbers: list[int]
) -> Counter[tuple[str, str]]:
    """Count one side of a file's changed lines per row and file type."""
    if path is None or not numbers:
        return Counter()
    kind, row = _file_type(path)
    if row != Row.CODE or kind != "Python":
        return Counter({(row, kind): len(numbers)})
    docstrings = _docstring_lines(show(revision, path))
    in_docstrings = sum(1 for number in numbers if number in docstrings)
    return Counter(
        {
            (Row.DOCSTRINGS, kind): in_docstrings,
            (Row.CODE, kind): len(numbers) - in_docstrings,
        }
    )


def _file_type(path: str) -> tuple[str, Row]:
    """Return a file's type name and its row, judged by its path."""
    file = PurePosixPath(path)
    found = next((kind for kind in FILE_TYPES if kind.extension == file.suffix), None)
    if found is None:
        name, row = file.suffix.removeprefix(".") or file.name, Row.OTHER
    else:
        name, row = found.name, found.row
    if path.startswith(TESTS_FOLDER):
        row = Row.TESTS
    return name, row


DOCUMENTED = ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef


def _docstring_lines(source: bytes) -> set[int]:
    """Return the line numbers of the module, class and function docstrings.

    The source stays bytes so Python reads its byte order mark and encoding
    line itself. Source that does not parse has no docstrings, so all its lines
    are code.
    """
    lines: set[int] = set()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return lines
    for node in ast.walk(tree):
        if not isinstance(node, DOCUMENTED):
            continue
        first = node.body[0] if node.body else None
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            lines.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    return lines
