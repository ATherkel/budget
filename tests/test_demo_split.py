# Copyright 2026 Therkel
"""Demo tests for the PR line split comment."""

from budget.demo_split import Envelope


def test_spending_lowers_what_is_left() -> None:
    """An envelope shows what is left after a purchase."""
    envelope = Envelope("Food", 100)

    assert envelope.spend(30) == 70


def test_overspending_goes_negative() -> None:
    envelope = Envelope("Food", 10)

    assert envelope.spend(25) == -15
