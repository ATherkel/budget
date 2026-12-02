# Copyright 2026 Therkel
"""The `sort` application operation: unknown transactions, one group at a time.

The current publication's unknowns are grouped by their normalised
description, so one answer can classify every transaction a group holds.

- `grouping`: the unknown groups and the unpaired transfer claims.
- `suggestion`: the categories to answer with, and the bank label's suggestion.
- `writing`: turning an answer into rules and categories.
- `saving`: writing them under the writer lock, checked, then published.
- `reports`: the progress line and the month table.
- `conversation`: the questions and answers at the terminal.
"""

from budget.sorting.conversation import sort_unknowns

__all__ = ["sort_unknowns"]
