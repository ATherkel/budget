# Copyright 2026 Therkel
"""What the line split table counts, and how it looks."""

from dataclasses import dataclass
from enum import StrEnum


class Row(StrEnum):
    """The table's rows, top to bottom.

    Example:
        >>> [str(row) for row in Row]
        ['Code', 'Docstrings', 'Tests', 'Other']

    """

    CODE = "Code"
    DOCSTRINGS = "Docstrings"
    TESTS = "Tests"
    OTHER = "Other"


@dataclass(frozen=True)
class FileType:
    """A file extension, its name in the table and the row its lines count in.

    Attributes:
        extension: The extension with its dot, such as ``".yml"``.
        name: The name the File types column shows, such as ``"YAML"``.
        row: The row its lines count in outside ``TESTS_FOLDER``.

    """

    extension: str
    name: str
    row: Row

    def __post_init__(self) -> None:
        """Refuse the Tests row, which only the tests folder decides.

        Raises:
            ValueError: The file type was given ``Row.TESTS``.

        """
        _refuse_tests(self.extension, self.row)


@dataclass(frozen=True)
class FileName:
    """An exact file name, its name in the table and the row it counts in.

    A listed file name comes before its extension, in any folder.

    Attributes:
        file_name: The file name, such as ``"README.md"``. Case is ignored.
        name: The name the File types column shows, such as ``"README"``.
        row: The row its lines count in outside ``TESTS_FOLDER``: Code or
            Other, never Tests.

    """

    file_name: str
    name: str
    row: Row

    def __post_init__(self) -> None:
        """Refuse the Tests row, which only the tests folder decides.

        Raises:
            ValueError: The file name was given ``Row.TESTS``.

        """
        _refuse_tests(self.file_name, self.row)


def _refuse_tests(listed: str, row: Row) -> None:
    """Raise if a listed extension or file name is given the Tests row.

    Args:
        listed: The extension or file name, for the error message.
        row: The row it was given.

    Raises:
        ValueError: The row is ``Row.TESTS``.

    """
    if row is Row.TESTS:
        message = f"{listed}: only the tests folder decides Tests"
        raise ValueError(message)


# Every line of every file under this folder counts as Tests.
TESTS_FOLDER = "tests/"

# The row each extension counts in outside the tests folder, unless FILE_NAMES
# lists the file. Python's docstrings
# move to the Docstrings row. An extension that isn't listed counts as Other,
# named by the extension itself, such as "csv".
FILE_TYPES = (
    FileType(".css", "CSS", Row.CODE),
    FileType(".html", "HTML", Row.CODE),
    FileType(".js", "JavaScript", Row.CODE),
    FileType(".md", "Markdown, not README", Row.OTHER),
    FileType(".ps1", "PowerShell", Row.CODE),
    FileType(".psm1", "PowerShell", Row.CODE),
    FileType(".py", "Python", Row.CODE),
    FileType(".sh", "Shell", Row.CODE),
    FileType(".sql", "SQL", Row.CODE),
    FileType(".toml", "TOML", Row.OTHER),
    FileType(".yaml", "YAML", Row.CODE),
    FileType(".yml", "YAML", Row.CODE),
)

# Files shown by their own name, whatever their extension.
FILE_NAMES = (FileName("README.md", "README", Row.OTHER),)

# GitHub colours numbers written as maths; it strips other styling. The
# table fills <colour> and <text>, for example "+59" in green.
COLOURED = r"$\color{<colour>}{\textsf{<text>}}$"
ADDED_COLOUR = "green"
DELETED_COLOUR = "red"
MINUS = "\N{MINUS SIGN}"
