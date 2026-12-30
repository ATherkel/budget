# Copyright 2026 Therkel
"""What the line split table counts, and how it looks."""

from dataclasses import dataclass
from enum import StrEnum


class Row(StrEnum):
    """The table's rows, top to bottom."""

    CODE = "Code"
    DOCSTRINGS = "Docstrings"
    TESTS = "Tests"
    OTHER = "Other"


@dataclass(frozen=True)
class FileType:
    """A file extension, its name in the table and the row its lines count in."""

    extension: str
    name: str
    row: Row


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
