# Copyright 2026 Therkel
"""The `sort` application operation: unknown transactions, one group at a time.

The current publication's unknowns are grouped by their normalised
description, so one answer can classify every transaction a group holds.

- `grouping`: the unknown groups and the unpaired transfer claims.
- `suggestion`: the categories to answer with, and the bank label's suggestion.
- `writing`: an answer's new rules and categories, as the files' text.
- `impact`: what an answer changes, by Gold's own classifier.
- `disclosure`: what is said about that impact before saving.
- `answering`: one answer, asked, shown, confirmed and saved.
- `saving`: writing them under the writer lock, checked, then published.
- `reports`: the progress line and the month table.
- `conversation`: the questions and answers at the terminal.
"""

from budget.sorting.conversation import sort_unknowns

__all__ = ["sort_unknowns"]
