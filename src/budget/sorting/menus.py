# Copyright 2026 Therkel
"""The draft's menus: a numbered list ending in Back, or a long list by pages."""

from collections.abc import Callable, Sequence
from typing import Final

from budget.sorting.colour import heading as bold_heading
from budget.sorting.colour import key
from budget.sorting.reports import say

# How many choices one page of a long list offers.
PAGE: Final = 6
# The key that goes back one step at any question, writing nothing.
BACK: Final = "b"


def choose(
    labels: Sequence[str],
    prompt: str,
    *,
    back: str = "Back",
    refused: Callable[[int], str | None] = lambda _: None,
) -> int | None:
    """Offer numbered labels and Back after them; return the index chosen.

    `None` is Back. `refused` says why a choice cannot be taken, if it cannot;
    it is asked again.
    """
    for number, label in enumerate(labels, start=1):
        say(f"{key(str(number))} {label}")
    last = len(labels) + 1
    say(f"{key(str(last))} {back} (or {BACK})")
    while True:
        typed = input(prompt).strip()
        if typed.lower() == BACK:
            return None
        if not _numbered(typed, last):
            say(f"Enter 1-{last} or {BACK}.")
        elif int(typed) == last:
            return None
        elif (why := refused(int(typed) - 1)) is not None:
            say(why)
        else:
            return int(typed) - 1


# The keys every page offers: next, previous and back.
_NAVIGATION: Final = frozenset({"n", "p", "b"})


def paged(heading: str, labels: Sequence[str], prompt: str) -> int | None:
    """Offer labels a page at a time; return the index chosen, or `None` for back.

    Next on the last page and previous on the first stay where they are.
    """
    chosen = _pages(heading, labels, prompt, PAGE, None)
    return None if isinstance(chosen, str) else chosen


def paged_with(
    heading: str,
    labels: Sequence[str],
    prompt: str,
    *,
    size: int,
    key: tuple[str, str],
) -> int | str | None:
    """Offer labels by pages, and one more key; return an index, the key or `None`.

    `key` is a letter and what it does, such as `("x", "exact priority")`.
    """
    letter = key[0]
    if letter in _NAVIGATION or letter.isdecimal():
        message = f"{letter!r} is a navigation key or a number"
        raise ValueError(message)
    return _pages(heading, labels, prompt, size, key)


def _pages(
    heading: str,
    labels: Sequence[str],
    prompt: str,
    size: int,
    extra: tuple[str, str] | None,
) -> int | str | None:
    """Offer labels a page at a time; return an index, the extra key or `None`."""
    pages = max(1, -(-len(labels) // size))
    keys = _NAVIGATION | ({extra[0]} if extra else set())
    hint = f"{extra[0]} {extra[1]}; " if extra else ""
    page = 0
    while True:
        shown = labels[page * size : (page + 1) * size]
        say("")
        say(f"{bold_heading(heading)} · page {page + 1}/{pages}")
        for number, label in enumerate(shown, start=1):
            say(f"{key(str(number))} {label}")
        say(f"Navigation: a number; {hint}n next; p previous; b back")
        while (typed := input(prompt).strip().lower()) not in keys and not (
            _numbered(typed, len(shown))
        ):
            say(f"Enter 1-{len(shown)}, {', '.join(sorted(keys - {'b'}))} or b.")
        if typed == "b":
            return None
        if extra and typed == extra[0]:
            return typed
        if typed in {"n", "p"}:
            page = min(max(page + (1 if typed == "n" else -1), 0), pages - 1)
            continue
        return page * size + int(typed) - 1


def browse(heading: str, cards: Sequence[str], prompt: str, *, size: int) -> None:
    """Show cards a page at a time until `b`; nothing is chosen.

    Next on the last page and previous on the first stay where they are.
    """
    pages = max(1, -(-len(cards) // size))
    page = 0
    while True:
        say("")
        say(f"{bold_heading(heading)} · page {page + 1}/{pages}")
        for card in cards[page * size : (page + 1) * size]:
            say(card)
        say("Navigation: n next; p previous; b back")
        while (typed := input(prompt).strip().lower()) not in _NAVIGATION:
            say("Enter n, p or b.")
        if typed == "b":
            return
        page = min(max(page + (1 if typed == "n" else -1), 0), pages - 1)


def _numbered(typed: str, count: int) -> bool:
    """Say whether the typed text is one of the numbers 1 to `count`."""
    return typed.isdecimal() and 1 <= int(typed) <= count
