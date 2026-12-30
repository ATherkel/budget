# Copyright 2026 Therkel
"""Write the Markdown table and footer the pull request comment shows."""

from scripts.pr_line_split.counting import Tally
from scripts.pr_line_split.diff import short_sha
from scripts.pr_line_split.settings import ADDED_COLOUR, DELETED_COLOUR, MINUS, Row


def format_table(tally: Tally) -> str:
    """Return the Markdown table of added and deleted lines per row."""
    total_added = sum(tally.added.values())
    total_deleted = sum(tally.deleted.values())
    changed = total_added + total_deleted
    lines = ["| Type | Share | Lines | File types |", "| --- | --- | --- | --- |"]
    for row in Row:
        added, deleted = tally.row(row)
        kinds = "<br>".join(
            f"{kind} {_lines_cell(kind_added, kind_deleted)}"
            for kind, kind_added, kind_deleted in tally.kinds(row)
        )
        share = _share(added + deleted, changed)
        lines.append(f"| {row} | {share} | {_lines_cell(added, deleted)} | {kinds} |")
    total = _lines_cell(total_added, total_deleted)
    lines.append(f"| **Total** | **100%** | **{total}** |  |")
    return "\n".join(lines) + "\n"


def footer(head: str) -> str:
    """Return a small line naming the commit the table is built from."""
    return f"\n<sub>Built from {short_sha(head)}</sub>\n"


def _lines_cell(added: int, deleted: int) -> str:
    """Return a Lines cell: a green ``+12``, `` / `` and a red minus ``3``."""
    plus = _coloured(ADDED_COLOUR, f"+{added}")
    minus = _coloured(DELETED_COLOUR, f"{MINUS}{deleted}")
    return f"{plus} / {minus}"


def _coloured(colour: str, text: str) -> str:
    """Return text that GitHub shows in a colour, written as maths."""
    return f"$\\color{{{colour}}}{{\\textsf{{{text}}}}}$"


def _share(changed: int, total: int) -> str:
    """Return ``changed`` as a whole percent of ``total`` changed lines."""
    return f"{round(100 * changed / total) if total else 0}%"
