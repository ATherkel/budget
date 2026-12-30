# Copyright 2026 Therkel
"""The three columns that say why a card table's row is there, as card cells.

The headings and texts are `display/classification.py`'s; this gives them
the card view model's `Column` and `Cell`.
"""

from budget.analytics import RowClassification
from budget.dashboard.display.classification import HEADINGS, texts
from budget.dashboard.features.report.card import Cell, Column

COLUMNS = tuple(Column(heading) for heading in HEADINGS)


def cells(classification: RowClassification) -> tuple[Cell, ...]:
    """Return the row's three cells under `COLUMNS`."""
    return tuple(
        Cell(column, text)
        for column, text in zip(COLUMNS, texts(classification), strict=True)
    )
