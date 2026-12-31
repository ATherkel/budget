# Copyright 2026 Therkel
"""A live synthetic dashboard that real-browser tests open."""

from dataclasses import dataclass
from datetime import UTC, datetime

from budget.profiles import Profile

NOW = datetime(2026, 5, 31, 22, 30, tzinfo=UTC)


@dataclass(frozen=True)
class BrowserDashboard:
    """A live dashboard and the synthetic profile behind it."""

    url: str
    profile: Profile
