# Copyright 2026 Therkel
"""Split a pull request's line counts into code, docstrings, tests and other.

Run as ``uv run python -m scripts.pr_line_split BASE HEAD``. The script reads
``git diff BASE...HEAD``, the range GitHub shows for a pull request, and prints
a Markdown table of added and deleted lines per row and file type, with a
footer naming the HEAD commit.

The folder holds one file per job:

- ``settings.py``: the rows, the file types and the colours.
- ``diff.py``: reads the diff and parses it into changed lines per file.
- ``counting.py``: which row and file type each changed line belongs to.
- ``table.py``: the Markdown the PR comment shows.
"""

import subprocess
import sys

from scripts.pr_line_split.counting import count_lines
from scripts.pr_line_split.table import footer, format_table

ARGUMENTS = ("BASE", "HEAD")


def main(argv: list[str]) -> int:
    """Print the line split table for ``git diff BASE...HEAD``."""
    if len(argv) != len(ARGUMENTS):
        sys.stderr.write(
            f"usage: python -m scripts.pr_line_split {' '.join(ARGUMENTS)}\n"
        )
        return 2
    base, head = argv
    try:
        comment = format_table(count_lines(base, head)) + footer(head)
    except subprocess.CalledProcessError as error:
        sys.stderr.write(error.stderr.decode("utf-8", "replace"))
        return 1
    except FileNotFoundError as error:
        sys.stderr.write(f"pr_line_split.py: {error}\n")
        return 1
    sys.stdout.write(comment)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
