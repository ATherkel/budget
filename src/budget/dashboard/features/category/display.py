# Copyright 2026 Therkel
"""What the category page prints, prepared so its template only loops and prints."""

from dataclasses import dataclass

from budget.analytics import SpendingDetail, SpendingDetailRow
from budget.dashboard.display.classification import texts
from budget.dashboard.display.notices import Notice, shown


@dataclass(frozen=True)
class DetailRow:
    """One row of the detail table and the cells that say why it is here."""

    row: SpendingDetailRow
    classification_cells: tuple[str, ...]


def subject_notices(detail: SpendingDetail) -> tuple[Notice, ...]:
    """Return the link from a Category to its whole group; a group has none."""
    return shown(
        (detail.subject.kind != "group", Notice("category/group_link.html")),
    )


def trust_notices(detail: SpendingDetail) -> tuple[Notice, ...]:
    """Return the notes on how far the detail's figures can be trusted, in order."""
    return shown(
        (detail.provisional is not None, Notice("category/provisional_note.html")),
        (detail.coverage.status != "complete", Notice("category/coverage_note.html")),
    )


def detail_rows(detail: SpendingDetail) -> tuple[DetailRow, ...]:
    """Return the detail's rows in its order, each with why it is here."""
    return tuple(DetailRow(row, texts(row.classification)) for row in detail.rows)
