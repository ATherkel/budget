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
TOTAL = "| **Total** | **<share>** | **<lines>** |  |"
LINES = "<added> / <deleted>"
FILE_TYPE = "<file_type> <lines>"
FILE_TYPE_SEPARATOR = "<br>"
FOOTER = "\n<sub>Built from <sha></sub>\n"
THIS_PR = "**This PR**\n\n<split>"
# The summary is the line a folded block shows; GitHub colours maths there too.
STACK = (
    "\n<details>\n"
    "<summary>Whole stack up to here, against <branch>:"
    " <lines>, <code_share> code</summary>\n\n"
    "<split>\n</details>\n"
)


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
    shares = _row_shares(tally)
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
                share=shares[row],
                lines=_lines_cell(added, deleted),
                file_types=file_types,
            )
        )
    total_share = "100%" if changed else "0%"
    lines.append(
        fill(TOTAL, share=total_share, lines=_lines_cell(total_added, total_deleted))
    )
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
        main: +600 / -20, 40% code``, holding the stack's table. The total
        is coloured as ``_lines_cell`` shows.

    """
    added = sum(stack.added.values())
    deleted = sum(stack.deleted.values())
    code_share = _row_shares(stack)[Row.CODE]
    return fill(THIS_PR, split=format_table(pr)) + fill(
        STACK,
        branch=default_branch,
        lines=_lines_cell(added, deleted),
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


def _row_shares(tally: Tally) -> dict[Row, str]:
    """Return each row's share of the tally's changed lines, as ``_shares`` rounds.

    The table's Share column and the stack summary's code share both come
    from here, so they always agree.

    Args:
        tally: The counts from ``counting.count_lines``.

    Returns:
        Each ``settings.Row`` and its share, such as ``"46%"``.

    """
    shares = _shares([sum(tally.row(row)) for row in Row])
    return dict(zip(Row, shares, strict=True))


def _shares(changed: list[int]) -> list[str]:
    """Return each row's share of all changed lines, adding up to 100%.

    Each share is rounded down to a whole percent, then the rows with the
    largest remainders get one more point each until the shares add up to 100.
    Ties go to the row higher up in the table.

    Args:
        changed: Each row's added plus deleted lines, in table order.

    Returns:
        One percent with a % sign per row, or all "0%" when nothing changed.

    Example:
        >>> _shares([5, 3, 5, 5])
        ['28%', '16%', '28%', '28%']

    """
    total = sum(changed)
    if not total:
        return ["0%"] * len(changed)
    exact = [100 * lines / total for lines in changed]
    percents = [int(share) for share in exact]
    spare = 100 - sum(percents)
    by_remainder = sorted(
        range(len(exact)), key=lambda index: percents[index] - exact[index]
    )
    for index in by_remainder[:spare]:
        percents[index] += 1
    return [f"{percent}%" for percent in percents]
