# Copyright 2026 Therkel
"""Write the Markdown table and footer the pull request comment shows."""

import re

from scripts.pr_line_split.counting import Tally
from scripts.pr_line_split.settings import (
    ADDED_COLOUR,
    COLOURED,
    DELETED_COLOUR,
    MINUS,
    Row,
)

# Each piece of the table, written as it appears. fill() swaps each <name>
# for its value.
HEADER = "| Type | Share | Lines | File types |\n| --- | --- | --- | --- |"
ROW = "| <row> | <share> | <lines> | <file_types> |"
TOTAL = "| **Total** | **100%** | **<lines>** |  |"
LINES = "<added> / <deleted>"
FILE_TYPE = "<file_type> <lines>"
FILE_TYPE_SEPARATOR = "<br>"
FOOTER = "\n<sub>Built from <sha></sub>\n"
THIS_PR = "**This PR**\n\n<split>"
# The summary is plain text: it is the line a folded block shows.
STACK = (
    "\n<details>\n"
    "<summary>Whole stack up to here, against <branch>:"
    " <lines>, <code_share> code</summary>\n\n"
    "<split>\n</details>\n"
)
PLAIN_LINES = "+<added> / <minus><deleted>"


PLACEHOLDER = re.compile(r"<([a-z_]+)>")
HTML_TAGS = frozenset({"br", "details", "sub", "summary"})


def fill(template: str, **values: str) -> str:
    """Return the template with each <name> replaced by its value.

    Every placeholder is replaced in one pass, so a value that holds ``<br>``
    or another ``<...>`` is never replaced again. The HTML tags in
    ``HTML_TAGS`` stay as they are.

    Args:
        template: Text with placeholders, such as ``"<file_type> <lines>"``.
        **values: The value for each placeholder.

    Returns:
        The filled-in text.

    Raises:
        KeyError: A placeholder has no value, so it's probably misspelled.

    Example:
        >>> fill("<file_type> <lines>", file_type="YAML", lines="+59 / -0")
        'YAML +59 / -0'

    """

    def value(match: re.Match[str]) -> str:
        if match[1] in HTML_TAGS:
            return match[0]
        return values[match[1]]

    return PLACEHOLDER.sub(value, template)


def format_table(tally: Tally) -> str:
    """Return the Markdown table of added and deleted lines per row.

    Args:
        tally: The counts from ``counting.count_lines``.

    Returns:
        The table, one row per ``settings.Row`` and a bold Total row, such as::

            | Type | Share | Lines | File types |
            | --- | --- | --- | --- |
            | Code | 46% | +99 / -5 | YAML +59 / -0<br>Python +40 / -5 |
            ...
            | **Total** | **100%** | **+216 / -10** |  |

        Each number is coloured as ``_lines_cell`` shows.

    """
    total_added = sum(tally.added.values())
    total_deleted = sum(tally.deleted.values())
    changed = total_added + total_deleted
    lines = [HEADER]
    for row in Row:
        added, deleted = tally.row(row)
        file_types = FILE_TYPE_SEPARATOR.join(
            fill(FILE_TYPE, file_type=file_type, lines=_lines_cell(plus, minus))
            for file_type, plus, minus in tally.file_types(row)
        )
        lines.append(
            fill(
                ROW,
                row=row,
                share=_share(added + deleted, changed),
                lines=_lines_cell(added, deleted),
                file_types=file_types,
            )
        )
    lines.append(fill(TOTAL, lines=_lines_cell(total_added, total_deleted)))
    return "\n".join(lines) + "\n"


def format_stacked(pr: Tally, stack: Tally, default_branch: str) -> str:
    """Return the PR's table and, folded under it, the whole stack's table.

    Args:
        pr: The counts of the PR's own diff, against its base.
        stack: The counts of the stack's diff, against the default branch.
        default_branch: The branch the stack is counted from, such as main.

    Returns:
        A "This PR" heading and the PR's table, then a folded block whose
        summary line reads, for example, ``Whole stack up to here, against
        main: +600 / -20, 40% code``, holding the stack's table.

    """
    added = sum(stack.added.values())
    deleted = sum(stack.deleted.values())
    code_share = _share(sum(stack.row(Row.CODE)), added + deleted)
    return fill(THIS_PR, split=format_table(pr)) + fill(
        STACK,
        branch=default_branch,
        lines=fill(PLAIN_LINES, added=str(added), minus=MINUS, deleted=str(deleted)),
        code_share=code_share,
        split=format_table(stack),
    )


def footer(head_sha: str) -> str:
    """Return a small line naming the commit the table is built from.

    GitHub links the short SHA to the commit.

    Args:
        head_sha: The pull request's head commit.

    Returns:
        A blank line, so the footer isn't read as a table row, then the footer.

    Example:
        ``footer("0cad3869204d2ca7d4ffdd229f78d428a2af2c9a")`` returns a blank
        line and ``<sub>Built from 0cad386</sub>``.

    """
    return fill(FOOTER, sha=head_sha[:7])


def _lines_cell(added: int, deleted: int) -> str:
    r"""Return a Lines cell: added lines in green, deleted lines in red.

    Args:
        added: Added lines.
        deleted: Deleted lines.

    Returns:
        The cell, written with ``settings.COLOURED``.

    Example:
        ``_lines_cell(59, 0)`` returns, with ``settings.MINUS`` before the 0::

            $\color{green}{\textsf{+59}}$ / $\color{red}{\textsf{-0}}$

    """
    return fill(
        LINES,
        added=fill(COLOURED, colour=ADDED_COLOUR, text=f"+{added}"),
        deleted=fill(COLOURED, colour=DELETED_COLOUR, text=f"{MINUS}{deleted}"),
    )


def _share(changed: int, total: int) -> str:
    """Return a row's share of all changed lines as a whole percent.

    Args:
        changed: The row's added plus deleted lines.
        total: All added plus deleted lines in the diff.

    Returns:
        The percent with a % sign, or "0%" when nothing changed.

    Example:
        >>> _share(3, 11)
        '27%'

    """
    return f"{round(100 * changed / total) if total else 0}%"
