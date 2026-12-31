# Copyright 2026 Therkel
"""An answer as a draft: its future matching criteria, its impact and next actions.

Nothing is written until Save is chosen; `writing` makes the files' new text
and `saving` writes it under the lock.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from enum import StrEnum
from typing import Final, Literal

from budget.profiles import Profile
from budget.sorting.cards import detail_card, sorted_cards
from budget.sorting.colour import heading, key
from budget.sorting.disclosure import impact_lines, ineffective_lines
from budget.sorting.grouping import UnknownGroup
from budget.sorting.impact import Impact, assess
from budget.sorting.menus import BACK, browse, choose, paged
from budget.sorting.priority import ask_priority
from budget.sorting.reports import INDENT, say
from budget.sorting.saving import Replacements, Saved, save
from budget.sorting.suggestion import categories, taxonomy
from budget.sorting.text_match import (
    Strategy,
    TextMatch,
    condition,
    group_text,
    invalid,
)
from budget.sorting.writing import NewCategory, ask_new_category, replacements
from budget.suggesting import toml_string

# The question an answer that changes sorted transactions asks before saving.
_CONFIRM: Final = "[y] save  [l] list every change  [b] back  [n] cancel: "
# The draft's next actions, numbered so the actions that edit it come first.
_TEXT: Final = "1"
_ACCOUNT: Final = "2"
_DIRECTION: Final = "3"
_OUTCOME: Final = "4"
_PRIORITY_ACTION: Final = "5"
_INSPECT: Final = "6"
_SAVE: Final = "7"
_CANCEL: Final = "8"
_ACTIONS: Final = {
    _TEXT: "Change text match",
    _ACCOUNT: "Change account",
    _DIRECTION: "Change direction",
    _OUTCOME: "Change outcome",
    _PRIORITY_ACTION: "Change priority",
    _INSPECT: "Inspect direct and changed rows",
    _SAVE: "Save",
    _CANCEL: f"Cancel draft (or {BACK})",
}
# The heading over the changes to transactions already sorted, how many of
# them show as cards, and the action that shows them all.
SORTED_CHANGES: Final = "ALREADY-SORTED TRANSACTIONS THAT WOULD CHANGE"
_STALE: Final = (
    "What this draft changes has changed since it was shown: nothing was written. "
    "Here is the draft again."
)
_CARDS: Final = 2
_INSPECT_SHOWN: Final = f"[{_INSPECT}] {_ACTIONS[_INSPECT]}"
# The heading over each page of the inspected rows, and how many cards a page
# shows: each takes nine or ten lines.
_INSPECTED: Final = "ALL MATCHES AND CLASSIFICATION CHANGES"
_CARD_PAGE: Final = 3
# What the criteria say of a field left as the group's default.
_ANY_ACCOUNT: Final = "any account"

type Sign = Literal["negative", "positive"]

# Each direction a rule can match, as the criteria say it, with its menu label.
_DIRECTIONS: Final[tuple[tuple[Sign | None, str, str], ...]] = (
    (None, "both directions", "Both directions"),
    ("negative", "outgoing", "Outgoing only"),
    ("positive", "incoming", "Incoming only"),
)
# A rule's priority when it names none, as `rules.toml` reads it.
_DEFAULT_PRIORITY: Final = 0
# The text strategies in the order they are offered, with their labels.
_STRATEGIES: Final = (
    (Strategy.EXACT, "Exact whole description"),
    (Strategy.CONTAINS, "Contains text"),
    (Strategy.STARTS_WITH, "Starts with text"),
    (Strategy.REGEX, "Regular expression"),
    (Strategy.NORMALISED, "Normalised description"),
)


class _Field(StrEnum):
    """A draft field the criteria mark as chosen once it is set explicitly."""

    TEXT = "text"
    ACCOUNT = "account"
    SIGN = "sign"
    OUTCOME = "outcome"
    PRIORITY = "priority"


@dataclass(frozen=True)
class _Draft:
    """The rule being drafted, and which of its fields were chosen explicitly."""

    text: TextMatch
    # A category's ID, `t` for a transfer claim, or `n` for the new category.
    answer: str
    new: NewCategory | None = None
    # The one account it matches, or `None` for any.
    account: str | None = None
    # The one amount sign it matches, or `None` for both.
    sign: Sign | None = None
    priority: int = _DEFAULT_PRIORITY
    chosen: frozenset[_Field] = frozenset()

    def marked(self, field: _Field) -> "_Draft":
        """Return the draft with the field marked chosen."""
        return replace(self, chosen=self.chosen | {field})

    @property
    def outcome(self) -> tuple[str, NewCategory | None]:
        """Return what the rule makes the transactions it matches."""
        return self.answer, self.new

    @property
    def lines(self) -> tuple[str, ...]:
        """Return the rule's lines between its ID and its outcome.

        A priority is written only when it is not the one a rule has by default.
        """
        filters = {"account": self.account, "amount_sign": self.sign}
        priority = (
            ()
            if self.priority == _DEFAULT_PRIORITY
            else (f"priority = {self.priority}",)
        )
        return (
            *priority,
            condition(self.text),
            *(
                f"when.{key} = {toml_string(value)}"
                for key, value in filters.items()
                if value is not None
            ),
        )


def classify(
    profile: Profile,
    group: UnknownGroup,
    answer: str,
    *,
    journal: list[Saved],
    remainder: bool = False,
) -> None:
    """Ask what `n` needs, then show the draft and save it if Save is chosen.

    `b` while `n` asks goes back to the group, with no draft shown. A save
    is added to `journal`, which undo takes back from.
    """
    new = ask_new_category(profile, group) if answer == "n" else None
    if answer == "n" and new is None:
        return
    # The draft for what a saved rule left of a group starts from the account
    # and direction all of it shares, so its rule does not also match what
    # the saved rule just sorted.
    baseline = _baseline(group, answer, new, remainder=remainder)
    _drafted(profile, group, baseline, journal=journal)


def _drafted(
    profile: Profile, group: UnknownGroup, baseline: _Draft, *, journal: list[Saved]
) -> None:
    """Show the draft and its actions, from `baseline`, until saved or cancelled."""
    new = baseline.new
    draft = baseline
    # Each edit takes the draft and the impact last shown, which names the
    # rules the draft overlaps.
    edits: Mapping[str, Callable[[_Draft, Impact | None], _Draft]] = {
        _TEXT: lambda draft, _: _change_text(group, draft, baseline),
        _ACCOUNT: lambda draft, _: _change_account(group, draft),
        _DIRECTION: lambda draft, _: _change_direction(draft),
        _OUTCOME: lambda draft, _: _change_outcome(profile, draft, new),
        _PRIORITY_ACTION: lambda draft, impact: _change_priority(draft, impact, group),
        _INSPECT: lambda draft, impact: _inspected(draft, impact, group),
    }

    def writes() -> Replacements:
        """Read the files and return the draft's new text for them."""
        return replacements(profile, group, draft.answer, draft.new, draft.lines)

    while True:
        impact = assess(profile, writes())
        names = {} if impact is None else impact.names
        for line in _criteria(draft, baseline, names):
            say(line)
        applicable = _shown(impact, group, draft)
        action = _action(applicable=applicable)
        if action in edits:
            draft = edits[action](draft, impact)
            continue
        confirmed = action != _CANCEL and _reclassifying_confirmed(impact, group)
        if confirmed is None:
            continue
        if not confirmed:
            say("Nothing was written.")
            say("")
            return
        if saved_as_shown(profile, impact, writes, journal=journal):
            return


def _baseline(
    group: UnknownGroup, answer: str, new: NewCategory | None, *, remainder: bool
) -> _Draft:
    """Return the group's own draft for the answer: what the criteria start from.

    The outcome was chosen with the answer; the rest are the group's defaults.
    """
    baseline = _Draft(
        group_text(group), answer, new, chosen=frozenset({_Field.OUTCOME})
    )
    if not remainder:
        return baseline
    return replace(baseline, account=_shared_account(group), sign=_shared_sign(group))


def _shared_account(group: UnknownGroup) -> str | None:
    """Return the one account the group's transactions are all on, if any."""
    accounts = {t.account_id for t in group.transactions}
    return accounts.pop() if len(accounts) == 1 else None


def _shared_sign(group: UnknownGroup) -> Sign | None:
    """Return the one sign the group's amounts all have, if any; zero has none."""
    signs = {_sign(t.amount) for t in group.transactions}
    return signs.pop() if len(signs) == 1 else None


def _sign(amount: Decimal) -> Sign | None:
    """Name an amount's sign as a rule's `amount_sign` does; zero has none."""
    if amount == 0:
        return None
    return "positive" if amount > 0 else "negative"


def _unmatched(draft: _Draft) -> str:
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


def _shown(impact: Impact | None, group: UnknownGroup, draft: _Draft) -> bool:
    """Show the draft's impact, or why it cannot apply; say whether it can."""
    if impact is None:
        say("Not measured: the input files do not load. Save shows why.")
        return True
    for line in impact_lines(impact):
        say(line)
    say(_direct(impact, group))
    say("")
    say(heading(SORTED_CHANGES))
    for line in sorted_cards(impact, shown=_CARDS, more=_INSPECT_SHOWN):
        say(line)
    members = {t.transaction_id for t in group.transactions}
    if impact.answers(members):
        return True
    say("")
    if not impact.matched & members:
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


def _direct(impact: Impact, group: UnknownGroup) -> str:
    """Say how many transactions the rule matches, in the group and elsewhere.

    A match it does not decide counts too, so text reaching other groups shows.
    """
    inside = len(impact.matched & {t.transaction_id for t in group.transactions})
    # A rule that matches nothing yet still says so: 0 in this group.
    total = len(impact.matched)
    noun = "transaction" if total == 1 else "transactions"
    return (
        f"Direct matches: the rule would match {total} {noun} directly: "
        f"{inside} in this group and {total - inside} elsewhere."
    )


def _reclassifying_confirmed(impact: Impact | None, group: UnknownGroup) -> bool | None:
    """After Save, ask once more if the draft changes transactions already sorted.

    `l` pages through every change, as [6] does, and asks again; `b` is
    `None`, back to the draft. Anything else but `y` declines, so an answer
    never re-sorts by default.
    """
    if impact is None or not impact.of_sorted:
        return True
    while (typed := input(_CONFIRM).strip().lower()) == "l":
        _browse_rows(impact, group)
    return None if typed == BACK else typed == "y"


def saved_as_shown(
    profile: Profile,
    impact: Impact | None,
    writes: Callable[[], Replacements],
    *,
    journal: list[Saved],
    stale: str = _STALE,
) -> bool:
    """Save the writes under the lock; say `stale` and `False` if it changed.

    A save is added to `journal`.
    """
    unchanged = True

    def confirmed() -> Replacements | None:
        """Make the files' new text under the lock, if its impact is the one shown."""
        nonlocal unchanged
        made = writes()
        # Compared even with no impact shown: files that did not load then
        # may load now, with an impact nobody saw.
        if assess(profile, made) != impact:
            say(stale)
            unchanged = False
            return None
        return made

    saved = save(profile, confirmed)
    if saved is not None:
        journal.append(saved)
    return unchanged


def _outcome(outcome: tuple[str, NewCategory | None], names: Mapping[str, str]) -> str:
    """Name the draft's outcome: its category by name, or a transfer claim."""
    answer, new = outcome
    if answer == "t":
        return "Transfer claim (paired only when its other leg is found)"
    return f"Category: {new.name if new is not None else names.get(answer, answer)}"


def _marker[T](now: T, was: T, *, chosen: bool, shown: Callable[[T], str] = str) -> str:
    """Mark a field as the group's default, chosen as it was, or changed from it.

    `was` is the field's value in the group's own draft; `shown` says a value
    as the criteria do.
    """
    if now != was:
        return f"[changed; was {shown(was)}]"
    return "[chosen]" if chosen else "[default]"


def _text_marker(draft: _Draft, baseline: _Draft) -> str:
    """Mark the draft's text against the group's own."""
    return _marker(draft.text, baseline.text, chosen=_Field.TEXT in draft.chosen)


def _account_shown(account: str | None) -> str:
    """Say an account filter as the criteria do."""
    return _ANY_ACCOUNT if account is None else account


def _direction_shown(sign: Sign | None) -> str:
    """Say a direction filter as the criteria do."""
    return next(said for each, said, _ in _DIRECTIONS if each == sign)


def _criteria(
    draft: _Draft, baseline: _Draft, names: Mapping[str, str]
) -> tuple[str, ...]:
    """Say what the draft's rule will match in future, and what it makes them.

    `names` names each category by ID.
    """
    chosen = draft.chosen
    account = _marker(
        draft.account,
        baseline.account,
        chosen=_Field.ACCOUNT in chosen,
        shown=_account_shown,
    )
    direction = _marker(
        draft.sign, baseline.sign, chosen=_Field.SIGN in chosen, shown=_direction_shown
    )
    outcome = _marker(
        draft.outcome,
        baseline.outcome,
        chosen=_Field.OUTCOME in chosen,
        shown=lambda o: _outcome(o, names),
    )
    priority = _marker(
        draft.priority, baseline.priority, chosen=_Field.PRIORITY in chosen
    )
    return (
        "",
        heading("FUTURE MATCHING CRITERIA"),
        f"{INDENT}Text: {_text_marker(draft, baseline)} {draft.text}",
        f"{INDENT}Account: {account} {_account_shown(draft.account)}",
        f"{INDENT}Direction: {direction} {_direction_shown(draft.sign)}",
        f"{INDENT}Outcome: {outcome} {_outcome(draft.outcome, names)}",
        f"{INDENT}Priority: {priority} {draft.priority}",
        "",
        heading("WHAT WOULD CHANGE"),
    )


def _action(*, applicable: bool) -> str:
    """Offer the draft's next actions until one is chosen, and return it.

    Save on a draft that cannot apply writes nothing and asks again.
    """
    say("")
    say(heading("NEXT ACTIONS"))
    for number, label in _ACTIONS.items():
        say(f"{key(number)} {label}")
    numbers = list(_ACTIONS)
    offered = f"{numbers[0]}-{numbers[-1]}"
    while (typed := input("Action: ").strip()) not in {*_ACTIONS, BACK} or (
        typed == _SAVE and not applicable
    ):
        say(
            "This draft cannot apply."
            if typed == _SAVE
            else f"Enter {offered} or {BACK}."
        )
    return _CANCEL if typed == BACK else typed


def _change_text(group: UnknownGroup, draft: _Draft, baseline: _Draft) -> _Draft:
    """Ask how the draft matches text, and the text; return the changed draft."""
    say("")
    say(heading("MATCH TEXT"))
    say(f"{INDENT}Current: {_text_marker(draft, baseline)} {draft.text}")
    strategy = _strategy(draft.text.strategy, unavailable=_unavailable(group))
    if strategy is None:
        return draft
    text = _typed_text(strategy, _suggestion(strategy, group, draft.text))
    if text is None:
        return draft
    return replace(draft, text=text).marked(_Field.TEXT)


def _change_account(group: UnknownGroup, draft: _Draft) -> _Draft:
    """Offer any account or one of the group's; return the draft matching it.

    `b` goes back with the draft as it was.
    """
    accounts = (None, *dict.fromkeys(t.account_id for t in group.transactions))
    labels = [
        f"{account or 'Any account'}{' [current]' if account == draft.account else ''}"
        for account in accounts
    ]
    index = paged("ACCOUNT FILTER", labels, "Account: ")
    if index is None:
        return draft
    return replace(draft, account=accounts[index]).marked(_Field.ACCOUNT)


def _change_direction(draft: _Draft) -> _Draft:
    """Offer both directions, money out or money in; return the draft matching it.

    Back keeps the draft as it was.
    """
    say("")
    say(heading("DIRECTION FILTER"))
    labels = [
        f"{label}{' [current]' if sign == draft.sign else ''}"
        for sign, _, label in _DIRECTIONS
    ]
    index = choose(labels, "Direction: ")
    if index is None:
        return draft
    return replace(draft, sign=_DIRECTIONS[index][0]).marked(_Field.SIGN)


def _change_outcome(
    profile: Profile, draft: _Draft, pending: NewCategory | None
) -> _Draft:
    """Ask what the rule should do, then which category; return the draft doing it.

    `pending` is the new category the answer asked for, offered again among
    the others. Back at either question keeps the draft as it was.
    """
    say("")
    say(heading("WHAT SHOULD THIS RULE DO?"))
    transfer = draft.answer == "t"
    labels = [
        f"Assign a category{'' if transfer else ' [current]'}",
        f"Treat as a transfer between accounts{' [current]' if transfer else ''}",
    ]
    index = choose(labels, "Outcome: ")
    if index is None:
        return draft
    if index == 1:
        say(
            "This creates a transfer claim. It remains unresolved until the "
            "classifier finds the matching transaction on the other account."
        )
        return replace(draft, answer="t", new=None).marked(_Field.OUTCOME)
    chosen = _category(profile, draft.answer, pending)
    if chosen is None:
        return draft
    new = pending if chosen == "n" else None
    return replace(draft, answer=chosen, new=new).marked(_Field.OUTCOME)


def _category(
    profile: Profile, current: str, pending: NewCategory | None
) -> str | None:
    """Offer the categories; return the ID chosen, `n` for the new one, or `None`.

    The new category asked with `n`, not written yet, comes first.
    """
    offered = [each for _, members in categories(taxonomy(profile)) for each in members]
    if pending is not None:
        offered.insert(0, ("n", pending.name))
    labels = [
        f"Category: {name}{' [current]' if category_id == current else ''}"
        for category_id, name in offered
    ]
    index = paged("OUTCOME", labels, "Outcome: ")
    return None if index is None else offered[index][0]


def _change_priority(
    draft: _Draft, impact: Impact | None, group: UnknownGroup
) -> _Draft:
    """Rank the draft against a rule it overlaps, or ask an exact priority.

    With no other rule matching what the draft matches, only an exact
    priority is asked. Back keeps the draft as it was.
    """
    overlapping = () if impact is None else impact.overlapping
    members = {t.transaction_id for t in group.transactions}
    priority = ask_priority(draft.priority, overlapping, members)
    if priority is None:
        return draft
    return replace(draft, priority=priority).marked(_Field.PRIORITY)


def _inspected(draft: _Draft, impact: Impact | None, group: UnknownGroup) -> _Draft:
    """Page through every row the draft matches or changes; return it as it was."""
    if impact is None:
        say("Nothing to inspect: the input files do not load.")
        return draft
    _browse_rows(impact, group)
    return draft


def _browse_rows(impact: Impact, group: UnknownGroup) -> None:
    """Page through every row the draft matches or changes, IDs and rules included."""
    if not impact.rows:
        say("No matching transactions.")
        return
    members = {t.transaction_id for t in group.transactions}
    cards = [detail_card(row, impact, members) for row in impact.rows]
    browse(_INSPECTED, cards, "Impact: ", size=_CARD_PAGE)


def _suggestion(strategy: Strategy, group: UnknownGroup, current: TextMatch) -> str:
    """Suggest the text a strategy starts from: the draft's own, or the group's."""
    if strategy is current.strategy:
        return current.pattern
    if strategy is Strategy.REGEX:
        return ""
    if strategy is Strategy.NORMALISED:
        return group.key
    return group.transactions[0].description


def _unavailable(group: UnknownGroup) -> frozenset[Strategy]:
    """Return the strategies a group's text cannot use.

    A description that normalises to no letters has no normalised text to match.
    """
    return frozenset({Strategy.NORMALISED} if group.exact else set[Strategy]())


def _strategy(
    current: Strategy, *, unavailable: frozenset[Strategy]
) -> Strategy | None:
    """Offer the text strategies until one is chosen; `None` to go back."""
    labels = [
        f"{label}{' [current]' if strategy is current else ''}"
        f"{' [unavailable here]' if strategy in unavailable else ''}"
        for strategy, label in _STRATEGIES
    ]

    def refused(index: int) -> str | None:
        """Say why a strategy the group cannot use is refused."""
        if _STRATEGIES[index][0] not in unavailable:
            return None
        return (
            "That strategy is unavailable for this draft: normalising removes "
            "every letter of this description."
        )

    index = choose(
        labels, "Text strategy: ", back="Back without changing text", refused=refused
    )
    return None if index is None else _STRATEGIES[index][0]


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
