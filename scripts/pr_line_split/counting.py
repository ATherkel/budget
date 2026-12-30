# Copyright 2026 Therkel
"""Decide which row and file type each changed line belongs to."""

import ast
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from scripts.pr_line_split.diff import FileChange
from scripts.pr_line_split.settings import FILE_NAMES, FILE_TYPES, TESTS_FOLDER, Row

# The nodes that can hold a docstring.
DOCUMENTED = ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef


@dataclass
class Tally:
    """Added and deleted line counts, keyed by row and file type.

    Attributes:
        added: Added lines per ``(row, file type)``, such as
            ``(Row.CODE, "Python"): 40``.
        deleted: Deleted lines, keyed the same way.

    """

    added: Counter[tuple[Row, str]] = field(default_factory=Counter)
    deleted: Counter[tuple[Row, str]] = field(default_factory=Counter)

    def row(self, row: Row) -> tuple[int, int]:
        """Return a row's lines summed over all its file types.

        Args:
            row: The row, such as ``Row.CODE``.

        Returns:
            The row's added and deleted lines, such as ``(99, 5)``.

        """
        added = sum(n for (key, _), n in self.added.items() if key == row)
        deleted = sum(n for (key, _), n in self.deleted.items() if key == row)
        return added, deleted

    def file_types(self, row: Row) -> list[tuple[str, int, int]]:
        """Return a row's file types, the most changed lines first.

        Ties are sorted by name, ignoring case.

        Args:
            row: The row, such as ``Row.CODE``.

        Returns:
            One ``(file type, added, deleted)`` per type, such as
            ``[("YAML", 59, 0), ("Python", 40, 5)]``.

        """
        file_types = {
            file_type for (key, file_type) in [*self.added, *self.deleted] if key == row
        }
        found = [
            (file_type, self.added[row, file_type], self.deleted[row, file_type])
            for file_type in file_types
        ]
        return sorted(found, key=lambda item: (-item[1] - item[2], item[0].casefold()))


def count_lines(changes: list[FileChange]) -> Tally:
    """Count the diff's added and deleted lines per row and file type.

    Added lines are judged against the new version of a file and deleted lines
    against the old one, so a deleted docstring counts as deleted Docstrings.

    Args:
        changes: Every changed file, from ``diff.parse_diff``.

    Returns:
        The counts the table is written from.

    """
    tally = Tally()
    for change in changes:
        tally.added += _count_side(change.new_path, change.new_source, change.added)
        tally.deleted += _count_side(change.old_path, change.old_source, change.deleted)
    return tally


def _count_side(
    path: str | None, source: Callable[[], bytes], numbers: list[int]
) -> Counter[tuple[Row, str]]:
    """Count one side of a file's changed lines per row and file type.

    Only Python code is split further: its docstring lines move to the
    Docstrings row. Every other file's lines all count in the file's row.

    Args:
        path: The file's path on this side, or None if the file doesn't
            exist there.
        source: Returns the file's contents on this side. It's only called
            for Python code, to find the docstrings.
        numbers: The changed line numbers on this side.

    Returns:
        Changed lines per ``(row, file type)``.

    """
    if path is None or not numbers:
        return Counter()
    file_type, row = _file_type(path)
    if row != Row.CODE or file_type != "Python":
        return Counter({(row, file_type): len(numbers)})
    docstrings = _docstring_lines(source())
    in_docstrings = sum(1 for number in numbers if number in docstrings)
    return Counter(
        {
            (Row.DOCSTRINGS, file_type): in_docstrings,
            (Row.CODE, file_type): len(numbers) - in_docstrings,
        }
    )


def _file_type(path: str) -> tuple[str, Row]:
    """Return a file's type name and its row, judged by its path.

    The name and row come from ``settings.FILE_NAMES``, then
    ``settings.FILE_TYPES``. File names and extensions ignore case.
    An extension that isn't listed is named by itself in lower case and counts
    as Other; a file without one is named by its file name. Anything under
    ``settings.TESTS_FOLDER`` counts as Tests.

    Args:
        path: The file's path from the repository root.

    Returns:
        The type's name and the row its lines count in.

    Example:
        >>> _file_type(".github/workflows/ci.yml")
        ('YAML', <Row.CODE: 'Code'>)
        >>> _file_type("tests/test_x.py")
        ('Python', <Row.TESTS: 'Tests'>)
        >>> _file_type("data.CSV")
        ('csv', <Row.OTHER: 'Other'>)

    """
    file = PurePosixPath(path)
    extension = file.suffix.casefold()
    file_name = file.name.casefold()
    listed = next(
        (each for each in FILE_NAMES if each.file_name.casefold() == file_name),
        None,
    ) or next((each for each in FILE_TYPES if each.extension == extension), None)
    if listed is None:
        file_type, row = extension.removeprefix(".") or file.name, Row.OTHER
    else:
        file_type, row = listed.name, listed.row
    if path.startswith(TESTS_FOLDER):
        row = Row.TESTS
    return file_type, row


def _docstring_lines(source: bytes) -> set[int]:
    """Return the line numbers of the module, class and function docstrings.

    Attribute docstrings (a string after an assignment) are not included, so
    they count as code.

    Args:
        source: The file's contents. It stays bytes so Python reads its byte
            order mark and encoding line itself.

    Returns:
        The 1-based numbers of every docstring line. Empty when the source
        doesn't parse, so all its lines count as code.

    Example:
        For ``def f():`` followed by a one-line docstring and ``return 1``,
        the result is ``{2}``.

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
