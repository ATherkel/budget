# Copyright 2026 Therkel
"""What the category page prints, prepared so its template only loops and prints."""

from dataclasses import dataclass

from budget.analytics import SpendingDetail, SpendingDetailRow
from budget.dashboard.display.classification import (
    category_name,
    classified_by,
    group_name,
)
from budget.dashboard.display.notices import Notice, shown

# Every row names what classified it and its Category and group.
_CLASSIFICATION_COLUMNS = ("Klassificeret af", "Kategori", "Gruppe")


@dataclass(frozen=True)
class DetailRow:
    """One row of the detail table and the cells that say why it is here."""

    row: SpendingDetailRow
    category_cells: tuple[str, ...]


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


def category_column(detail: SpendingDetail) -> tuple[str, ...]:
    """Return the headings of the columns that say why each row is here."""
    del detail
    return _CLASSIFICATION_COLUMNS


def detail_rows(detail: SpendingDetail) -> tuple[DetailRow, ...]:
    """Return the detail's rows in its order, each with why it is here."""
    return tuple(
        DetailRow(
            row,
            (
                classified_by(row.classification),
                category_name(row.classification),
                group_name(row.classification),
            ),
        )
        for row in detail.rows
    )
