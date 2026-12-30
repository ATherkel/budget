# Copyright 2026 Therkel
"""Write the Markdown table and footer the pull request comment shows."""

import re

from scripts.pr_line_split.counting import Tally
from scripts.pr_line_split.diff import short_sha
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
ROW = "| <row> | <share> | <lines> | <file types> |"
TOTAL = "| **Total** | **100%** | **<lines>** |  |"
LINES = "<added> / <deleted>"
FILE_TYPE = "<name> <lines>"
FILE_TYPE_SEPARATOR = "<br>"
FOOTER = "\n<sub>Built from <sha></sub>\n"


PLACEHOLDER = re.compile(r"<([a-z ]+)>")


def fill(template: str, **values: str) -> str:
    """Return the template with each <name> replaced by its value, in one pass."""
    named = {name.replace("_", " "): value for name, value in values.items()}
    return PLACEHOLDER.sub(lambda match: named.get(match[1], match[0]), template)


def format_table(tally: Tally) -> str:
    """Return the Markdown table of added and deleted lines per row."""
    total_added = sum(tally.added.values())
    total_deleted = sum(tally.deleted.values())
    changed = total_added + total_deleted
    lines = [HEADER]
    for row in Row:
        added, deleted = tally.row(row)
        file_types = FILE_TYPE_SEPARATOR.join(
            fill(FILE_TYPE, name=name, lines=_lines_cell(name_added, name_deleted))
            for name, name_added, name_deleted in tally.kinds(row)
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


def footer(head: str) -> str:
    """Return a small line naming the commit the table is built from."""
    return fill(FOOTER, sha=short_sha(head))


def _lines_cell(added: int, deleted: int) -> str:
    """Return a Lines cell: a green ``+12``, `` / `` and a red minus ``3``."""
    return fill(
        LINES,
        added=fill(COLOURED, colour=ADDED_COLOUR, text=f"+{added}"),
        deleted=fill(COLOURED, colour=DELETED_COLOUR, text=f"{MINUS}{deleted}"),
    )


def _share(changed: int, total: int) -> str:
    """Return ``changed`` as a whole percent of ``total`` changed lines."""
    return f"{round(100 * changed / total) if total else 0}%"
