# Copyright 2026 Therkel
"""Demo module for the PR line split comment.

It exists only to give the line split table a mix of code and docstrings.
Nothing imports it.
"""


class Envelope:
    """A named pot of money for one month.

    Args:
        name: The envelope's name, such as "Food".
        limit: The most the household plans to spend.

    """

    def __init__(self, name: str, limit: int) -> None:
        """Store the name and the limit."""
        self.name = name
        self.limit = limit
        self.spent = 0

    def spend(self, amount: int) -> int:
        """Record a purchase and return what is left.

        Args:
            amount: What the purchase cost.

        Returns:
            The money left in the envelope, which may be negative.

        """
        # Overspending is allowed; the dashboard shows it in red.
        self.spent += amount
        return self.limit - self.spent
