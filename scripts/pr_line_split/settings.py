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
        if self.row is Row.TESTS:
            message = f"{self.extension}: only the tests folder decides Tests"
            raise ValueError(message)


# Every line of every file under this folder counts as Tests.
TESTS_FOLDER = "tests/"

# The row each extension counts in outside the tests folder. Python's docstrings
# move to the Docstrings row. An extension that isn't listed counts as Other,
# named by the extension itself, such as "csv".
FILE_TYPES = (
    FileType(".css", "CSS", Row.CODE),
    FileType(".html", "HTML", Row.CODE),
    FileType(".js", "JavaScript", Row.CODE),
    FileType(".md", "Markdown", Row.OTHER),
    FileType(".ps1", "PowerShell", Row.CODE),
    FileType(".psm1", "PowerShell", Row.CODE),
    FileType(".py", "Python", Row.CODE),
    FileType(".sh", "Shell", Row.CODE),
    FileType(".sql", "SQL", Row.CODE),
    FileType(".toml", "TOML", Row.OTHER),
    FileType(".yaml", "YAML", Row.CODE),
    FileType(".yml", "YAML", Row.CODE),
)

# GitHub colours numbers written as maths; it strips other styling. The
# table fills <colour> and <text>, for example "+59" in green.
COLOURED = r"$\color{<colour>}{\textsf{<text>}}$"
ADDED_COLOUR = "green"
DELETED_COLOUR = "red"
MINUS = "\N{MINUS SIGN}"
