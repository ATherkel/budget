# Copyright 2026 Therkel
"""What a row's "Klassificeret af", "Kategori" and "Gruppe" columns say.

Every table that lists transactions takes these headings and texts from
here, so a rule, decision or Category reads the same on every page.
"""

from typing import assert_never

from budget.analytics import RowClassification

# The headings of the three columns, in the order every table shows them.
HEADINGS = ("Klassificeret af", "Kategori", "Gruppe")


def texts(classification: RowClassification) -> tuple[str, str, str]:
    """Return the row's three cells, in `HEADINGS` order; blank without a Category."""
    return (
        classified_by(classification),
        classification.category_name or "",
        classification.group_name or "",
    )


def classified_by(classification: RowClassification) -> str:
    """Name what decided the row: its rules, its decision, or why neither did."""
    decided = classification.classified_by
    match decided.source:
        case "rule":
            return ", ".join(decided.rule_ids)
        case "manual":
            return f"Beslutning {decided.decision_id}"
        case "transfer_match":
            return "Overførselsmatch"
        case "unclassified":
            return "Ikke klassificeret"
        case _:
            assert_never(decided.source)
