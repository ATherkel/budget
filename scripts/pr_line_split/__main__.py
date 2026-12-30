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
from pathlib import Path

from scripts.pr_line_split.counting import count_lines
from scripts.pr_line_split.diff import NoPrefixError, NotFullContextError, parse_diff
from scripts.pr_line_split.table import footer, format_stacked, format_table

USAGE = (
    "usage: git diff -U999999 --find-renames BASE...HEAD"
    " | python -m scripts.pr_line_split HEAD_SHA"
    " [--stack DEFAULT_BRANCH STACK_DIFF_FILE]\n"
)
PREFIX_HINT = (
    "Is diff.noprefix set? Add --src-prefix=a/ --dst-prefix=b/ to the git diff."
)


def main(argv: list[str]) -> int:
    """Print the line split table for the diff on stdin.

    With ``--stack``, the PR's table is followed by a folded table of the
    whole stack, counted from STACK_DIFF_FILE: the same kind of diff, taken
    over DEFAULT_BRANCH...HEAD.

    Args:
        argv: The command-line arguments: HEAD_SHA, then optionally
            ``--stack DEFAULT_BRANCH STACK_DIFF_FILE``.

    Returns:
        0 when the table is printed; 1 when stdin is empty, a diff isn't
        full context or lacks git's a/ and b/, or the stack diff file can't
        be read; and 2 for wrong arguments.

    """
    if len(argv) not in {1, 4} or argv[1:2] not in ([], ["--stack"]):
        sys.stderr.write(USAGE)
        return 2
    head_sha, *stack = argv
    # surrogateescape keeps bytes that aren't UTF-8, so files rebuild exactly.
    diff = sys.stdin.buffer.read().decode("utf-8", "surrogateescape")
    if not diff:
        sys.stderr.write("pr_line_split: no diff on stdin. Did git fail?\n")
        return 1
    try:
        table = _count_and_format(diff, stack) + footer(head_sha)
    except NotFullContextError as error:
        sys.stderr.write(f"pr_line_split: {error} isn't shown in full context.\n")
        sys.stderr.write(USAGE)
        return 1
    except NoPrefixError as error:
        sys.stderr.write(
            f"pr_line_split: {error} has no a/ or b/ prefix. {PREFIX_HINT}\n"
        )
        return 1
    except StackDiffError as error:
        sys.stderr.write(f"pr_line_split: {error}\n")
        return 1
    # Written as bytes: Windows would write text in its code page, which has
    # no minus sign, and with CRLF line endings.
    sys.stdout.buffer.write(table.encode("utf-8"))
    return 0


def _count_and_format(diff: str, stack: list[str]) -> str:
    """Return the PR's table, with the stack's folded under it when asked.

    Args:
        diff: The PR's full-context diff.
        stack: ``["--stack", DEFAULT_BRANCH, STACK_DIFF_FILE]``, or empty.

    Returns:
        The tables, without the footer.

    Raises:
        StackDiffError: The stack diff file is missing, unreadable, not
            full context or without git's a/ and b/.

    """
    tally = count_lines(parse_diff(diff))
    if not stack:
        return format_table(tally)
    _, default_branch, stack_file = stack
    # An empty file is a stack with no changes, such as a PR that undoes the
    # one below it. The workflow stops on a git failure before this runs.
    try:
        stack_diff = Path(stack_file).read_bytes()
    except OSError as error:  # Missing, a folder, or not readable.
        message = f"no stack diff in {stack_file}. Did git fail?"
        raise StackDiffError(message) from error
    try:
        stack_changes = parse_diff(stack_diff.decode("utf-8", "surrogateescape"))
    except NotFullContextError as error:
        message = f"{error} isn't shown in full context in {stack_file}."
        raise StackDiffError(message) from error
    except NoPrefixError as error:
        message = f"{error} has no a/ or b/ prefix in {stack_file}. {PREFIX_HINT}"
        raise StackDiffError(message) from error
    return format_stacked(tally, count_lines(stack_changes), default_branch)


class StackDiffError(Exception):
    """The ``--stack`` diff file can't be counted; the message says why."""


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
