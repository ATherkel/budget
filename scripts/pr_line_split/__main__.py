# Copyright 2026 Therkel
r"""Split a pull request's line counts into code, docstrings, tests and other.

Run as::

    git diff -U999999 --find-renames BASE...HEAD \
        | python -m scripts.pr_line_split HEAD_SHA

``BASE...HEAD`` is the range GitHub shows for a pull request. ``-U999999``
puts every line of each changed file in the diff, so the script can find
Python docstrings without calling git. It prints a Markdown table of added and
deleted lines per row and file type, with a footer naming HEAD_SHA.

The folder holds one file per job:

- ``settings.py``: the rows, the file types and the colours.
- ``diff.py``: parses the diff into each file's versions and changed lines.
- ``counting.py``: which row and file type each changed line belongs to.
- ``table.py``: the Markdown the PR comment shows.
"""

import sys

from scripts.pr_line_split.counting import count_lines
from scripts.pr_line_split.diff import NoPrefixError, NotFullContextError, parse_diff
from scripts.pr_line_split.table import footer, format_table

USAGE = (
    "usage: git diff -U999999 --find-renames BASE...HEAD"
    " | python -m scripts.pr_line_split HEAD_SHA\n"
)


def main(argv: list[str]) -> int:
    """Print the line split table for the diff on stdin.

    Args:
        argv: The command-line arguments: only HEAD_SHA.

    Returns:
        0 when the table is printed, 1 when the diff is empty, isn't full
        context or its paths lack git's a/ and b/, and 2 for a wrong number
        of arguments.

    """
    if len(argv) != 1:
        sys.stderr.write(USAGE)
        return 2
    (head_sha,) = argv
    # surrogateescape keeps bytes that aren't UTF-8, so files rebuild exactly.
    diff = sys.stdin.buffer.read().decode("utf-8", "surrogateescape")
    if not diff:
        sys.stderr.write("pr_line_split: no diff on stdin. Did git fail?\n")
        return 1
    try:
        changes = parse_diff(diff)
    except NotFullContextError as error:
        sys.stderr.write(f"pr_line_split: {error} isn't shown in full context.\n")
        sys.stderr.write(USAGE)
        return 1
    except NoPrefixError as error:
        sys.stderr.write(
            f"pr_line_split: {error} has no a/ or b/ prefix. Is diff.noprefix"
            " set? Add --src-prefix=a/ --dst-prefix=b/ to the git diff.\n"
        )
        return 1
    table = format_table(count_lines(changes)) + footer(head_sha)
    # Written as bytes: Windows would write text in its code page, which has
    # no minus sign, and with CRLF line endings.
    sys.stdout.buffer.write(table.encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
