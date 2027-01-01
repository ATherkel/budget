# Copyright 2026 Therkel
"""An answer as a draft: its future matching criteria, its impact and next actions.

Nothing is written until Save is chosen; `writing` makes the files' new text
and `saving` writes it under the lock.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import partial
from typing import Final

from budget.profiles import Profile
from budget.sorting.cards import confirm, ineffective_lines, inspect_rows, preview
from budget.sorting.grouping import UnknownGroup
from budget.sorting.impact import Impact, assess
from budget.sorting.menus import choose, heading, paged
from budget.sorting.priority import ask_priority
from budget.sorting.reports import INDENT, say
from budget.sorting.saving import Replacements, Saved, save
from budget.sorting.suggestion import categories, taxonomy
from budget.sorting.writing import (
    NewCategory,
    Strategy,
    TextMatch,
    ask_new_category,
    condition,
    group_text,
    invalid,
    replacements,
)
from budget.suggesting import toml_string

_EDIT: Final = {
    "Text": "Change text match",
    "Account": "Change account",
    "Direction": "Change direction",
    "Outcome": "Change outcome",
    "Priority": "Change priority",
}
_ACTIONS: Final = (*_EDIT.values(), "Inspect direct and changed rows", "Save")
_DIRECTIONS: Final = {
    None: "both directions",
    "negative": "outgoing",
    "positive": "incoming",
}
_STRATEGIES: Final = {
    Strategy.EXACT: "Exact whole description",
    Strategy.CONTAINS: "Contains text",
    Strategy.STARTS_WITH: "Starts with text",
    Strategy.REGEX: "Regular expression",
    Strategy.NORMALISED: "Normalised description",
}


@dataclass(frozen=True)
class Draft:
    """The rule being edited. Chosen fields distinguish accepting from defaulting."""

    text: TextMatch
    answer: str
    new: NewCategory | None
    account: str | None = None
    sign: str | None = None
    priority: int = 0
    chosen: frozenset[str] = frozenset({"Outcome"})

    def writes(self, profile: Profile, group: UnknownGroup) -> Replacements:
        """Render the rule against the files as they stand now."""
        lines = [condition(self.text)]
        if self.priority:
            lines.insert(0, f"priority = {self.priority}")
        for field, value in (("account", self.account), ("amount_sign", self.sign)):
            if value is not None:
                lines.append(f"when.{field} = {toml_string(value)}")
        return replacements(profile, [(group, lines)], self.answer, self.new)

    def fields(self, names: Mapping[str, str]) -> dict[str, str]:
        """Display each field the same way in current and previous values."""
        name = self.new.name if self.new else names.get(self.answer, self.answer)
        return {
            "Text": str(self.text),
            "Account": self.account or "any account",
            "Direction": _DIRECTIONS[self.sign],
            "Outcome": "Transfer claim (paired only when its other leg is found)"
            if self.answer == "t"
            else f"Category: {name}",
            "Priority": str(self.priority),
        }


def _only[T](values: set[T]) -> T | None:
    return values.pop() if len(values) == 1 else None


def classify(
    profile: Profile, group: UnknownGroup, answer: str, *, remainder: bool
) -> Saved | None:
    """Edit a draft until it is cancelled or the displayed impact is saved."""
    new = ask_new_category(profile, group) if answer == "n" else None
    if answer == "n" and new is None:
        return None
    initial = Draft(group_text(group), answer, new)
    if remainder:
        initial = replace(
            initial,
            account=_only({t.account_id for t in group.transactions}),
            sign=_only({_sign(t.amount) for t in group.transactions}),
        )
    return _run(profile, group, initial)


def _run(profile: Profile, group: UnknownGroup, initial: Draft) -> Saved | None:
    draft = initial
    while True:
        writes = partial(draft.writes, profile, group)
        impact = assess(profile, writes())
        fields = _criteria(draft, initial, impact)
        applicable = _shown(impact, group, draft)
        say("", heading("NEXT ACTIONS"))
        blocked = (
            None if applicable else (_ACTIONS.index("Save"), "This draft cannot apply.")
        )
        action = choose(_ACTIONS, "Action: ", back="Cancel draft", blocked=blocked)
        if action is None:
            break
        if action < len(_EDIT):
            editor = _Editor(profile, group, initial.new, impact, fields["Text"])
            draft = editor.edit(list(_EDIT)[action], draft)
            continue
        if action == len(_EDIT):
            inspect_rows(impact, group.ids)
            continue
        consent = confirm(impact, group.ids)
        if consent == "b":
            continue
        if consent != "y":
            break
        try:
            return commit_preview(profile, impact, writes)
        except StalePreviewError:
            say(
                "What this draft changes has changed since it was shown: "
                "nothing was written. Here is the draft again."
            )
    say("Nothing was written.", "")
    return None


def _criteria(draft: Draft, initial: Draft, impact: Impact | None) -> dict[str, str]:
    names = {} if impact is None else impact.names
    defaults = initial.fields(names)
    lines = {}
    say("", heading("FUTURE MATCHING CRITERIA"))
    for field, value in draft.fields(names).items():
        marker = "chosen" if field in draft.chosen else "default"
        if defaults[field] != value:
            marker = f"changed; was {defaults[field]}"
        lines[field] = f"[{marker}] {value}"
        say(f"{INDENT}{field}: {lines[field]}")
    return lines


def _sign(amount: Decimal) -> str | None:
    if not amount:
        return None
    return "positive" if amount > 0 else "negative"


def _unmatched(draft: Draft) -> str:
    """Say that the draft's rule matches none of its group, and what to change.

    With no filter set only the text can be at fault.
    """
    lead = "CANNOT APPLY: This answer sorts none of them:"
    if draft.account is None and draft.sign is None:
        return (
            f"{lead} its text matches none of this group. Change it with "
            "[1] Change text match, or cancel the draft."
        )
    return (
        f"{lead} its criteria match none of this group. Change the text, account "
        "or direction with [1]-[3], or cancel the draft."
    )


def _shown(impact: Impact | None, group: UnknownGroup, draft: Draft) -> bool:
    """Show the draft's impact, or why it cannot apply; say whether it can."""
    if impact is None:
        say(
            "",
            heading("WHAT WOULD CHANGE"),
            "Not measured: the input files do not load. Save shows why.",
        )
        return True
    members = group.ids
    preview(impact, members)
    if impact.answers(members):
        return True
    say("")
    if not impact.matched.keys() & members:
        say(_unmatched(draft))
        return False
    ids = [t.transaction_id for t in group.transactions]
    # A tie at one priority is broken by ranking the draft above it.
    way_out = (
        "Rank the draft above them with [5] Change priority, or cancel the draft."
        if any(impact.after[t].review_kind == "rule-conflict" for t in ids)
        else "Cancel the draft, then skip the group with s or change those rules "
        "in rules.toml."
    )
    first, *reasons = ineffective_lines(impact, ids)
    if not reasons:
        say(f"CANNOT APPLY: {first} {way_out}")
        return False
    say(f"CANNOT APPLY: {first}")
    for line in (*reasons, way_out):
        say(line)
    return False


class StalePreviewError(Exception):
    """The locked impact differs from what the operator saw."""


def commit_preview(
    profile: Profile, impact: Impact | None, writes: Callable[[], Replacements]
) -> Saved | None:
    """Recreate both files and impact under the writer lock."""

    def checked() -> Replacements:
        made = writes()
        if assess(profile, made) != impact:
            raise StalePreviewError
        return made

    return save(profile, checked)


@dataclass
class _Editor:
    profile: Profile
    group: UnknownGroup
    pending: NewCategory | None
    impact: Impact | None
    text: str

    def edit(self, field: str, draft: Draft) -> Draft:
        changed = self._pick(field, draft)
        return (
            draft
            if changed is None
            else replace(changed, chosen=draft.chosen | {field})
        )

    def _pick(self, field: str, draft: Draft) -> Draft | None:
        match field:
            case "Text":
                return _change_text(self.group, draft, self.text)
            case "Account":
                accounts = [
                    None,
                    *dict.fromkeys(t.account_id for t in self.group.transactions),
                ]
                labels = [
                    _label(a or "Any account", current=a == draft.account)
                    for a in accounts
                ]
                index = paged("ACCOUNT FILTER", labels, "Account: ")
                return (
                    None if index is None else replace(draft, account=accounts[index])
                )
            case "Direction":
                say("", heading("DIRECTION FILTER"))
                labels = [
                    _label(label, current=sign == draft.sign)
                    for sign, label in zip(
                        _DIRECTIONS,
                        ("Both directions", "Outgoing only", "Incoming only"),
                        strict=True,
                    )
                ]
                index = choose(labels, "Direction: ")
                return (
                    None
                    if index is None
                    else replace(draft, sign=list(_DIRECTIONS)[index])
                )
            case "Outcome":
                return _change_outcome(self.profile, draft, self.pending)
            case _:
                priority = ask_priority(
                    draft.priority,
                    self.impact.overlapping if self.impact else (),
                    self.group.ids,
                )
                return None if priority is None else replace(draft, priority=priority)


def _label(text: str, *, current: bool) -> str:
    return text + " [current]" if current else text


def _change_outcome(
    profile: Profile, draft: Draft, pending: NewCategory | None
) -> Draft | None:
    say("", heading("WHAT SHOULD THIS RULE DO?"))
    labels = [
        _label("Assign a category", current=draft.answer != "t"),
        _label("Treat as a transfer between accounts", current=draft.answer == "t"),
    ]
    index = choose(labels, "Outcome: ")
    if index is None:
        return None
    if index:
        say(
            "This creates a transfer claim. It remains unresolved until the "
            "classifier finds the matching transaction on the other account."
        )
        return replace(draft, answer="t", new=None)
    offered = [each for _, members in categories(taxonomy(profile)) for each in members]
    if pending:
        offered.insert(0, ("n", pending.name))
    labels = [
        _label(f"Category: {name}", current=i == draft.answer) for i, name in offered
    ]
    index = paged("OUTCOME", labels, "Outcome: ")
    if index is None:
        return None
    answer = offered[index][0]
    return replace(draft, answer=answer, new=pending if answer == "n" else None)


def _change_text(group: UnknownGroup, draft: Draft, current: str) -> Draft | None:
    say("", heading("MATCH TEXT"), f"{INDENT}Current: {current}")
    labels = [
        _label(label, current=k == draft.text.strategy)
        for k, label in _STRATEGIES.items()
    ]
    blocked = None
    if group.exact:
        labels[-1] += " [unavailable here]"
        blocked = (
            len(labels) - 1,
            (
                "That strategy is unavailable for this draft: normalising removes "
                "every letter of this description."
            ),
        )
    index = choose(
        labels, "Text strategy: ", back="Back without changing text", blocked=blocked
    )
    if index is None:
        return None
    strategy = list(_STRATEGIES)[index]
    text = _typed_text(strategy, _suggestion(strategy, group, draft.text))
    return None if text is None else replace(draft, text=text)


def _suggestion(strategy: Strategy, group: UnknownGroup, current: TextMatch) -> str:
    """Suggest the text a strategy starts from: the draft's own, or the group's."""
    if strategy is current.strategy:
        return current.pattern
    if strategy is Strategy.REGEX:
        return ""
    if strategy is Strategy.NORMALISED:
        return group.key
    return group.transactions[0].description


def _typed_text(strategy: Strategy, suggestion: str) -> TextMatch | None:
    """Ask the text for a strategy until it is valid; `None` if `b` goes back."""
    say(f"{INDENT}Strategy: {strategy}")
    say(
        f'{INDENT}Suggestion: "{suggestion}"'
        if suggestion
        else f"{INDENT}Suggestion: none"
    )
    while True:
        typed = input("Text (Enter keeps suggestion; b goes back): ").strip()
        if typed.lower() == "b":
            return None
        text = TextMatch(strategy, typed or suggestion)
        problem = invalid(text)
        if problem is None:
            return text
        say(f"Invalid match: {problem}")
