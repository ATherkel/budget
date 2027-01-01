# Copyright 2026 Therkel
"""The sort page (`/sortering`): tick the suggested categories, save them at once.

ADR-022 lets this page write, through the same operation `budget sort` uses.
"""

from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import Form, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from budget.analytics import NothingPublishedError
from budget.backups import LostStoreError, UnsupportedStoresError
from budget.dashboard.display.amounts import amount
from budget.dashboard.features import Dashboard, Feature
from budget.gold.store import GoldStore
from budget.locking import WriterLockHeldError
from budget.profiles import Profile
from budget.sort_answers import (
    ImpactChangedError,
    SavedWithoutBackupError,
    category_drafts,
    measure,
    require_saving_allowed,
    save,
)
from budget.sort_suggestions import Suggestion, group_suggestions
from budget.sorting import Group, money_out_sorted


@dataclass(frozen=True)
class SortRow:
    """One suggested group as the page lists it."""

    number: int
    name: str
    answer: str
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
        answer=f"{suggestion.category_id}:{group.name}",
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


CHANGED = (
    "Listen er ændret, siden du åbnede den, så intet er gemt. Her er den nye liste."
)


BUSY = "Budget gemmer noget andet lige nu, så intet er gemt. Prøv igen om lidt."


NO_BACKUP = (
    "Der kan ikke tages en backup lige nu, så intet er gemt. "
    "Kør budget backup på pc'en for at se hvorfor."
)


SAVED_WITHOUT_BACKUP = (
    "Svarene er gemt, men der kunne ikke tages en backup bagefter. "
    "Kør budget backup på pc'en."
)


class WouldMoveSortedError(Exception):
    """The ticked answers would also move transactions that are sorted already.

    The terminal asks about such a change; the page has no room to, so it
    saves nothing.
    """

    def __init__(self, count: int) -> None:
        """Say how many would move, and what to do instead."""
        noun = "sorteret postering" if count == 1 else "sorterede posteringer"
        super().__init__(
            f"Svarene ville også ændre {count} {noun}, så intet er gemt. "
            "Fjern fluebenet, eller sortér med budget sort på pc'en."
        )


class ShownChangedError(Exception):
    """A ticked answer is no longer what the page suggests for its group."""


def save_ticked(profile: Profile, ticked: Collection[str]) -> None:
    """Save each ticked answer, `category:group`, in one publish.

    Each must still be the group's suggestion, so what was shown is what is
    saved; nothing ticked saves nothing.
    """
    if not ticked:
        return
    require_saving_allowed(profile)
    suggested = {
        f"{suggestion.category_id}:{item.group.name}": (
            item.group,
            suggestion.category_id,
        )
        for item in group_suggestions(profile)
        if (suggestion := item.suggestion) is not None
    }
    if not set(ticked) <= suggested.keys():
        raise ShownChangedError
    answers = [suggested[answer] for answer in ticked]
    drafts = category_drafts(profile, answers)
    impact = measure(profile, drafts)
    if impact.changed:
        raise WouldMoveSortedError(len(impact.changed))
    save(profile, drafts, shown=impact)


# Why a save wrote nothing, as the page says it.
REFUSALS: dict[type[Exception], str] = {
    ImpactChangedError: CHANGED,
    ShownChangedError: CHANGED,
    WriterLockHeldError: BUSY,
    UnsupportedStoresError: NO_BACKUP,
    LostStoreError: NO_BACKUP,
}


def _register(dashboard: Dashboard) -> None:
    """Serve the sort page at `/sortering`, and saving it."""
    page = dashboard.templates.get_template("sorting/sorting.html")

    @dashboard.app.get("/sortering")
    def sorting(request: Request) -> Response:
        return dashboard.for_reader(
            request,
            lambda: HTMLResponse(
                page.render(sort=sort_page(dashboard.profile), notices=())
            ),
        )

    def refused(notice: str, status_code: int = 409) -> Response:
        """Show the list again as it stands now, with why nothing was saved."""
        shown = page.render(sort=sort_page(dashboard.profile), notices=(notice,))
        return HTMLResponse(shown, status_code=status_code)

    @dashboard.app.post("/sortering")
    def save_sorting(
        request: Request,
        publication: Annotated[int, Form()],
        answer: Annotated[list[str] | None, Form()] = None,
    ) -> Response:
        def saved() -> Response:
            if publication != sort_page(dashboard.profile).publication_id:
                return refused(CHANGED)
            try:
                save_ticked(dashboard.profile, answer or [])
            except WouldMoveSortedError as error:
                return refused(str(error))
            except tuple(REFUSALS) as error:
                return refused(REFUSALS[type(error)])
            except SavedWithoutBackupError:
                return refused(SAVED_WITHOUT_BACKUP, status_code=200)
            return RedirectResponse("/sortering", status_code=303)

        return dashboard.for_reader(request, saved)


SORTING = Feature(folder=Path(__file__).parent, register=_register)
