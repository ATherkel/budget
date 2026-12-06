# Copyright 2026 Therkel
"""The header's switch between the light and the dark colour scheme.

It adds no routes: `base.html` includes its button, and the browser keeps the
reader's choice, so the server never learns it.
"""

from pathlib import Path

from budget.dashboard.features import Dashboard, Feature


def _register(_dashboard: Dashboard) -> None:
    """Add nothing: the toggle is a template, a stylesheet and a script."""


THEME = Feature(folder=Path(__file__).parent, register=_register)
