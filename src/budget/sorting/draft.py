# Copyright 2026 Therkel
"""An answer as a draft: its future matching criteria, its impact and next actions.

Nothing is written until Save is chosen; `writing` makes the files' new text
and `saving` writes it under the lock.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Final, Literal

from budget.profiles import Profile
from budget.sorting.disclosure import (
    change_line,
    impact_lines,
    ineffective_reason,
    sorted_lines,
)
from budget.sorting.grouping import UnknownGroup
from budget.sorting.impact import Impact, assess
from budget.sorting.reports import INDENT, say
from budget.sorting.saving import Replacements, save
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
_CONFIRM: Final = "[y] save  [l] list every change  [n] cancel: "
# The draft's next actions, numbered so the actions that edit it come first.
_TEXT: Final = "1"
_ACCOUNT: Final = "2"
_DIRECTION: Final = "3"
_OUTCOME: Final = "4"
_SAVE: Final = "7"
_CANCEL: Final = "8"
_ACTIONS: Final = {
    _TEXT: "Change text match",
    _ACCOUNT: "Change account",
    _DIRECTION: "Change direction",
    _OUTCOME: "Change outcome",
    _SAVE: "Save",
    _CANCEL: "Cancel draft",
}
# What the criteria say of a field left as the group's default.
_ANY_ACCOUNT: Final = "any account"

type Sign = Literal["negative", "positive"]

# Each direction a rule can match, as the criteria say it, with its menu label.
_DIRECTIONS: Final[tuple[tuple[Sign | None, str, str], ...]] = (
    (None, "both directions", "Both directions"),
    ("negative", "outgoing", "Outgoing only"),
    ("positive", "incoming", "Incoming only"),
)
# How many choices one page of a long list offers.
_PAGE: Final = 6
# A rule's priority when it names none, as `rules.toml` reads it.
_PRIORITY: Final = 0
# The text strategies in the order they are offered, with their labels.
_STRATEGIES: Final = (
    (Strategy.EXACT, "Exact whole description"),
    (Strategy.CONTAINS, "Contains text"),
    (Strategy.STARTS_WITH, "Starts with text"),
    (Strategy.REGEX, "Regular expression"),
    (Strategy.NORMALISED, "Normalised description"),
)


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
    chosen: frozenset[str] = frozenset()

    @property
    def outcome(self) -> tuple[str, NewCategory | None]:
        """Return what the rule makes the transactions it matches."""
        return self.answer, self.new

    @property
    def when(self) -> tuple[str, ...]:
        """Return the rule's condition lines."""
        filters = {"account": self.account, "amount_sign": self.sign}
        return (
            condition(self.text),
            *(
                f"when.{key} = {toml_string(value)}"
                for key, value in filters.items()
                if value is not None
            ),
        )


def classify(
    profile: Profile, group: UnknownGroup, answer: str, *, remainder: bool = False
) -> None:
    """Ask what `n` needs, then show the draft and save it if Save is chosen.

    The draft for what a saved rule left of a group starts from the account
    and direction all of it shares, so its rule does not also match what the
    saved rule just sorted.
    """
    new = ask_new_category(profile, group) if answer == "n" else None
    # The outcome was chosen with the answer; the rest are the group's defaults.
    baseline = _Draft(group_text(group), answer, new, chosen=frozenset({"outcome"}))
    if remainder:
        baseline = replace(
            baseline, account=_shared_account(group), sign=_shared_sign(group)
        )
    draft = baseline
    edits: Mapping[str, Callable[[UnknownGroup, _Draft, _Draft], _Draft]] = {
        _TEXT: _change_text,
        _ACCOUNT: _change_account,
        _DIRECTION: _change_direction,
        _OUTCOME: lambda _, draft, __: _change_outcome(profile, draft, new),
    }

    def writes() -> Replacements:
        """Read the files and return the draft's new text for them."""
        return replacements(profile, group, draft.answer, draft.new, draft.when)

    while True:
        impact = assess(profile, writes())
        names = {} if impact is None else impact.names
        for line in _criteria(draft, baseline, names):
            say(line)
        applicable = _shown(impact, group, draft)
        action = _action(applicable=applicable)
        if action in edits:
            draft = edits[action](group, draft, baseline)
            continue
        if action == _CANCEL or not _reclassifying_confirmed(impact):
            say("Nothing was written.")
            say("")
            return
        if _saved_as_shown(profile, impact, writes):
            return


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
    for line in impact_lines(impact, _matched(draft.text)):
        say(line)
    say(_direct(impact, group))
    if impact.of_sorted:
        for line in sorted_lines(impact):
            say(line)
    members = {t.transaction_id for t in group.transactions}
    if impact.answers(members):
        return True
    say("")
    if not impact.matched & members:
        say(_unmatched(draft))
        return False
    problem = ineffective_reason(impact, group.transactions[0].transaction_id)
    say(
        f"CANNOT APPLY: {problem} Cancel the draft, then skip the group with "
        "s or change those rules in rules.toml."
    )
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


def _reclassifying_confirmed(impact: Impact | None) -> bool:
    """After Save, ask once more if the draft changes transactions already sorted.

    `l` lists every change and asks again; anything but `y` or `l` declines,
    so an answer never re-sorts by default.
    """
    if impact is None or not impact.of_sorted:
        return True
    while (typed := input(_CONFIRM).strip().lower()) == "l":
        say("Every change:")
        for change in impact.changes:
            say(change_line(change, impact))
    return typed == "y"


def _saved_as_shown(
    profile: Profile, impact: Impact | None, writes: Callable[[], Replacements]
) -> bool:
    """Save the draft under the lock; say `False` if its impact had changed."""
    unchanged = True

    def confirmed() -> Replacements | None:
        """Make the files' new text under the lock, if its impact is the one shown."""
        nonlocal unchanged
        made = writes()
        # Compared even with no impact shown: files that did not load then
        # may load now, with an impact nobody saw.
        if assess(profile, made) != impact:
            say(
                "What this draft changes has changed since it was shown: nothing "
                "was written. Here is the draft again."
            )
            unchanged = False
            return None
        return made

    save(profile, confirmed)
    return unchanged


def _matched(text: TextMatch) -> str:
    """Say which descriptions the draft's rule matches."""
    match text.strategy:
        case Strategy.EXACT:
            return f'description is exactly "{text.pattern}"'
        case Strategy.NORMALISED:
            return f'normalised description is "{text.pattern}"'
        case Strategy.REGEX:
            return f'description matches the regex "{text.pattern}"'
        case _:
            return f'description {text.strategy} "{text.pattern}"'


def _outcome(outcome: tuple[str, NewCategory | None], names: Mapping[str, str]) -> str:
    """Name the draft's outcome: its category by name, or a transfer claim."""
    answer, new = outcome
    if answer == "t":
        return "Transfer claim (paired only when its other leg is found)"
    return f"Category: {new.name if new is not None else names.get(answer, answer)}"


def _marker(
    field: str, draft: _Draft, baseline: _Draft, shown: Callable[[Any], str] = str
) -> str:
    """Mark a field as the group's default, chosen as it was, or changed from it.

    `shown` says a value of the field as the criteria do.
    """
    if getattr(draft, field) != getattr(baseline, field):
        return f"[changed; was {shown(getattr(baseline, field))}]"
    return "[chosen]" if field in draft.chosen else "[default]"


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
    account = _marker("account", draft, baseline, _account_shown)
    direction = _marker("sign", draft, baseline, _direction_shown)
    outcome = _marker("outcome", draft, baseline, lambda o: _outcome(o, names))
    return (
        "",
        "FUTURE MATCHING CRITERIA",
        f"{INDENT}Text: {_marker('text', draft, baseline)} {draft.text}",
        f"{INDENT}Account: {account} {_account_shown(draft.account)}",
        f"{INDENT}Direction: {direction} {_direction_shown(draft.sign)}",
        f"{INDENT}Outcome: {outcome} {_outcome(draft.outcome, names)}",
        f"{INDENT}Priority: [default] {_PRIORITY}",
        "",
        "WHAT WOULD CHANGE",
    )


def _action(*, applicable: bool) -> str:
    """Offer the draft's next actions until one is chosen, and return it.

    Save on a draft that cannot apply writes nothing and asks again.
    """
    say("")
    say("NEXT ACTIONS")
    for number, label in _ACTIONS.items():
        say(f"[{number}] {label}")
    numbers = list(_ACTIONS)
    offered = f"{', '.join(numbers[:-1])} or {numbers[-1]}"
    while (typed := input("Action: ").strip()) not in _ACTIONS or (
        typed == _SAVE and not applicable
    ):
        say("This draft cannot apply." if typed == _SAVE else f"Enter {offered}.")
    return typed


def _change_text(group: UnknownGroup, draft: _Draft, baseline: _Draft) -> _Draft:
    """Ask how the draft matches text, and the text; return the changed draft."""
    say("")
    say("MATCH TEXT")
    say(f"{INDENT}Current: {_marker('text', draft, baseline)} {draft.text}")
    strategy = _strategy(draft.text.strategy, unavailable=_unavailable(group))
    if strategy is None:
        return draft
    text = _typed_text(strategy, _suggestion(strategy, group, draft.text))
    if text is None:
        return draft
    return replace(draft, text=text, chosen=draft.chosen | {"text"})


def _change_account(group: UnknownGroup, draft: _Draft, baseline: _Draft) -> _Draft:
    """Offer any account or one of the group's; return the draft matching it.

    `b` goes back with the draft as it was.
    """
    del baseline
    accounts = (None, *dict.fromkeys(t.account_id for t in group.transactions))
    labels = [
        f"{account or 'Any account'}{' [current]' if account == draft.account else ''}"
        for account in accounts
    ]
    index = _paged("ACCOUNT FILTER", labels, "Account: ")
    if index is None:
        return draft
    return replace(draft, account=accounts[index], chosen=draft.chosen | {"account"})


def _change_direction(group: UnknownGroup, draft: _Draft, baseline: _Draft) -> _Draft:
    """Offer both directions, money out or money in; return the draft matching it.

    The last number goes back with the draft as it was.
    """
    del group, baseline
    say("")
    say("DIRECTION FILTER")
    for number, (sign, _, label) in enumerate(_DIRECTIONS, start=1):
        say(f"[{number}] {label}{' [current]' if sign == draft.sign else ''}")
    back = str(len(_DIRECTIONS) + 1)
    say(f"[{back}] Back")
    numbers = {str(n): each[0] for n, each in enumerate(_DIRECTIONS, start=1)}
    while (typed := input("Direction: ").strip()) not in numbers:
        if typed == back:
            return draft
        say(f"Enter 1-{back}.")
    return replace(draft, sign=numbers[typed], chosen=draft.chosen | {"sign"})


def _change_outcome(
    profile: Profile, draft: _Draft, pending: NewCategory | None
) -> _Draft:
    """Ask what the rule should do, then which category; return the draft doing it.

    `pending` is the new category the answer asked for, offered again among
    the others. Back at either question keeps the draft as it was.
    """
    say("")
    say("WHAT SHOULD THIS RULE DO?")
    transfer = draft.answer == "t"
    say(f"[1] Assign a category{'' if transfer else ' [current]'}")
    say(f"[2] Treat as a transfer between accounts{' [current]' if transfer else ''}")
    say("[3] Back")
    while (typed := input("Outcome: ").strip()) not in {"1", "2"}:
        if typed == "3":
            return draft
        say("Enter 1-3.")
    if typed == "2":
        say(
            "This creates a transfer claim. It remains unresolved until the "
            "classifier finds the matching transaction on the other account."
        )
        return replace(draft, answer="t", new=None, chosen=draft.chosen | {"outcome"})
    chosen = _category(profile, draft.answer, pending)
    if chosen is None:
        return draft
    new = pending if chosen == "n" else None
    return replace(draft, answer=chosen, new=new, chosen=draft.chosen | {"outcome"})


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
    index = _paged("OUTCOME", labels, "Outcome: ")
    return None if index is None else offered[index][0]


def _paged(heading: str, labels: Sequence[str], prompt: str) -> int | None:
    """Offer labels a page at a time; return the index chosen, or `None` for back."""
    pages = max(1, -(-len(labels) // _PAGE))
    page = 0
    while True:
        shown = labels[page * _PAGE : (page + 1) * _PAGE]
        say("")
        say(f"{heading} · page {page + 1}/{pages}")
        for number, label in enumerate(shown, start=1):
            say(f"[{number}] {label}")
        say("Navigation: a number; n next; p previous; b back")
        while (typed := input(prompt).strip().lower()) not in {"n", "p", "b"} and not (
            _numbered(typed, len(shown))
        ):
            say(f"Enter 1-{len(shown)}, n, p or b.")
        if typed == "b":
            return None
        if typed in {"n", "p"}:
            page = min(max(page + (1 if typed == "n" else -1), 0), pages - 1)
            continue
        return page * _PAGE + int(typed) - 1


def _numbered(typed: str, count: int) -> bool:
    """Say whether the typed text is one of the numbers 1 to `count`."""
    return typed.isdecimal() and 1 <= int(typed) <= count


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
    numbers = {str(n): s for n, (s, _) in enumerate(_STRATEGIES, start=1)}
    for number, (strategy, label) in enumerate(_STRATEGIES, start=1):
        mark = " [current]" if strategy is current else ""
        mark += " [unavailable here]" if strategy in unavailable else ""
        say(f"[{number}] {label}{mark}")
    back = str(len(_STRATEGIES) + 1)
    say(f"[{back}] Back without changing text")
    while True:
        typed = input("Text strategy: ").strip()
        if typed == back:
            return None
        if typed not in numbers:
            say(f"Enter 1-{back}.")
        elif numbers[typed] in unavailable:
            say(
                "That strategy is unavailable for this draft: normalising "
                "removes every letter of this description."
            )
        else:
            return numbers[typed]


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
