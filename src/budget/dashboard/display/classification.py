# Copyright 2026 Therkel
"""What a row's "Klassificeret af", "Kategori" and "Gruppe" cells say.

Every table that lists transactions takes these texts from here, so a rule,
decision or Category reads the same on every page.
"""

from budget.analytics import RowClassification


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
        case _:
            return "Ikke klassificeret"


def category_name(classification: RowClassification) -> str:
    """Return the row's Category, blank when it has none."""
    return classification.category_name or ""


def group_name(classification: RowClassification) -> str:
    """Return the row's Category group, blank when it has none."""
    return classification.group_name or ""
