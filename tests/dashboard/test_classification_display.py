# Copyright 2026 Therkel
"""What a row's "Klassificeret af" says for each way a transaction is decided.

Expected values are the texts `presentation-layer.md` names.
"""

import pytest

from budget.analytics import RowClassification
from budget.dashboard.display.classification import classified_by
from budget.gold import Classification


@pytest.mark.parametrize(
    ("decided", "text"),
    [
        (Classification("rule", rule_ids=("r-netto",)), "r-netto"),
        (Classification("rule", rule_ids=("r-home", "r-ikea")), "r-home, r-ikea"),
        (
            Classification("manual", rule_ids=("r-home",), decision_id="d-0001"),
            "Beslutning d-0001",
        ),
        (Classification("transfer_match"), "Overførselsmatch"),
        (Classification("unclassified"), "Ikke klassificeret"),
    ],
)
def test_classified_by_names_what_decided_the_row(
    decided: Classification, text: str
) -> None:
    assert classified_by(RowClassification(decided)) == text
