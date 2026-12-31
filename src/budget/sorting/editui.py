# Copyright 2026 Therkel
"""Edit an unsaved answer."""

import re
from dataclasses import replace

from budget.inputs import Taxonomy
from budget.sorting.draft import Draft
from budget.sorting.state import State
from budget.sorting.terminal import ask, say


def marker(draft: Draft, key: str, value: str) -> str:
    """Distinguish a default from a selected value or a revision."""
    if key not in draft.previous:
        return f"{value} (default)"
    old = draft.previous[key]
    return (
        f"{value} (chosen)"
        if old in {"any", value}
        else f"{value} (changed from {old})"
    )


def describe(draft: Draft, taxonomy: Taxonomy) -> None:
    """Explain how future transactions would match this rule."""
    text = marker(
        draft,
        "text",
        f"{draft.mode} {draft.text}" if draft.text.strip() else "exact empty text",
    )
    if draft.batch:
        text = "normalized " + ", ".join(draft.batch)
    account = marker(draft, "account", draft.account)
    direction = marker(draft, "direction", draft.direction)
    outcome = marker(draft, "outcome", draft.category or "transfer claim")
    say(f"Draft  Future {text} -> {outcome}")
    if draft.category:
        category = taxonomy.categories[draft.category]
        group = taxonomy.groups[category.group_id]
        say(f"{category.name} [{group.group_id}]  {group.name}  {group.direction}")
    say("priority " + marker(draft, "priority", str(draft.priority)))
    say(f"Account {account}  Direction {direction}")


def edit_text(draft: Draft) -> Draft:
    """Reject invalid expressions without losing a valid edit."""
    modes = ["normalized", "exact", "contains", "starts-with", "regex"]
    while True:
        mode = ask(
            "1 normalized, 2 exact, 3 contains, 4 starts-with, 5 regex, b back"
        ).casefold()
        if mode == "b":
            return draft
        if mode in {"1", "2", "3", "4", "5"}:
            mode = modes[int(mode) - 1]
        if mode not in modes:
            continue
        text = ask(f"Text (Enter keeps {draft.text}, b back)") or draft.text
        if text.casefold() == "b":
            continue
        if mode == "regex":
            try:
                re.compile(text, re.IGNORECASE)
            except (re.error, OverflowError, RecursionError) as error:
                say(f"Invalid regex ({error}). Kept previous match.")
                return draft
        return replace(
            draft,
            mode=mode,
            text=text,
            previous={**draft.previous, "text": f"{draft.mode} {draft.text}"},
        )


def edit(draft: Draft, action: str, state: State) -> Draft:
    """Scope a draft to a text, account or amount sign."""
    if action == "1":
        return edit_text(draft)
    if action == "2":
        accounts = state.inputs.configuration.accounts
        account = ask("Account ID, any, b back  " + ", ".join(accounts))
        if account in accounts or account == "any":
            return replace(
                draft,
                account=account,
                previous={**draft.previous, "account": draft.account},
            )
    if action == "3":
        sign = ask("in positive, out negative, any, b back").casefold()
        sign = {"in": "positive", "out": "negative"}.get(sign, sign)
        if sign in {"positive", "negative", "any"}:
            return replace(
                draft,
                direction=sign,
                previous={**draft.previous, "direction": draft.direction},
            )
    return draft


def priority(draft: Draft, overlaps: dict[str, int]) -> Draft:
    """Compare with a named rule or choose an integer."""
    while True:
        choice = ask("Priority integer or below, equal, above, b back").casefold()
        if choice == "b":
            return draft
        if choice in {"above", "equal", "below"}:
            key = ask("Overlapping rule ID, b back")
            if key.casefold() == "b":
                continue
            if key not in overlaps:
                say("Choose a listed rule ID.")
                continue
            value = overlaps[key] + {"below": -1, "equal": 0, "above": 1}[choice]
        else:
            try:
                value = int(choice)
            except ValueError:
                say("Enter an integer.")
                continue
        return replace(
            draft,
            priority=value,
            previous={**draft.previous, "priority": str(draft.priority)},
        )
