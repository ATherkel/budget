# Copyright 2026 Therkel
"""The sort page (`/sortering`): tick the suggested categories, save them at once.

ADR-022 lets this page write, through the same operation `budget sort` uses.
"""

from dataclasses import dataclass
from pathlib import Path

from fastapi import Request, Response
from fastapi.responses import HTMLResponse

from budget.analytics import NothingPublishedError
from budget.dashboard.display.amounts import amount
from budget.dashboard.features import Dashboard, Feature
from budget.gold.store import GoldStore
from budget.profiles import Profile
from budget.sort_suggestions import Suggestion, group_suggestions
from budget.sorting import Group, money_out_sorted


@dataclass(frozen=True)
class SortRow:
    """One suggested group as the page lists it."""

    number: int
    name: str
    category: str
    confidence: str
    size: str
    out: str


@dataclass(frozen=True)
class SortPage:
    """What the sort page shows, built from one publication."""

    publication_id: int
    rows: tuple[SortRow, ...]
    unsuggested: str
    progress: str


def sort_page(profile: Profile) -> SortPage:
    """Build the page from the current publication."""
    with GoldStore(profile, read_only=True) as store:
        publication = store.current()
        if publication is None:
            raise NothingPublishedError
        names = {
            c.category_id: c.name
            for c in store.open(publication.publication_id).categories()
        }
    found = group_suggestions(profile)
    suggested = [(i.group, s) for i in found if (s := i.suggestion) is not None]
    return SortPage(
        publication_id=publication.publication_id,
        rows=tuple(
            _row(number, group, suggestion, names)
            for number, (group, suggestion) in enumerate(suggested, 1)
        ),
        unsuggested=_unsuggested(len(found) - len(suggested)),
        progress=f"{money_out_sorted(profile)} % af pengene ud er sorteret.",
    )


def _row(
    number: int, group: Group, suggestion: Suggestion, names: dict[str, str]
) -> SortRow:
    """Describe one suggested group in the household's words."""
    count = len(group.transactions)
    return SortRow(
        number=number,
        name=group.name,
        category=names[suggestion.category_id],
        confidence=f"{int(suggestion.confidence * 100)} % enige",
        size=f"{count} {'postering' if count == 1 else 'posteringer'}",
        out=f"{amount(group.money_out, group.currency)} ud",
    )


def _unsuggested(count: int) -> str:
    """Say how many groups have no suggestion, and where to sort them."""
    if count == 1:
        return "1 gruppe uden forslag. Sortér den med budget sort på pc'en."
    return f"{count} grupper uden forslag. Sortér dem med budget sort på pc'en."


def _register(dashboard: Dashboard) -> None:
    """Serve the sort page at `/sortering`."""
    page = dashboard.templates.get_template("sorting/sorting.html")

    @dashboard.app.get("/sortering")
    def sorting(request: Request) -> Response:
        return dashboard.for_reader(
            request,
            lambda: HTMLResponse(page.render(sort=sort_page(dashboard.profile))),
        )


SORTING = Feature(folder=Path(__file__).parent, register=_register)
