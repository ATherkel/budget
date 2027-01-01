# Copyright 2026 Therkel
"""`budget sort` at a terminal: show each group and read the person's answer."""

import re
import sys
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal

from budget.colours import BOLD, GREEN, RED, keys, paint
from budget.inputs import load_configuration
from budget.inputs.rules import AssignCategory, ClaimTransfer, Rule, RuleConditions
from budget.inputs.taxonomy import CategoryDirection, CategoryGroup
from budget.profiles import Profile
from budget.prompting import a_terminal_is_available
from budget.sort_answers import (
    ChangedSinceSavedError,
    Draft,
    Impact,
    ImpactChangedError,
    Saved,
    UnknownCategoryError,
    UnknownGroupError,
    category_draft,
    category_drafts,
    matching_rules,
    measure,
    new_category_draft,
    require_saving_allowed,
    save,
    transfer_draft,
    transfer_drafts,
    undo,
)
from budget.sort_categories import NoSuchNumberError, category_for, search
from budget.sort_suggestions import Suggestion, group_suggestions
from budget.sort_unsure import (
    RuleNotEditableError,
    UnsureRule,
    change,
    confirm,
    unsure_rules,
)
from budget.sorting import Group, groups, progress, transfer_pairs
from budget.suggesting import slug

# How many of a group's transactions it shows before the question.
EXAMPLES = 3
# How many of a group's transactions `i` shows before asking for more.
PAGE = 20


def noun(count: int, word: str) -> str:
    """Return the word as `count` of it reads: one transaction, two transactions."""
    return word if count == 1 else f"{word}s"


def heading(group: Group, number: int, total: int) -> str:
    """Return the lines that open a group: its name, count and sums."""
    return (
        f"{paint(f'Group {number} of {total}: {group.name}', BOLD)}\n"
        f"  {len(group.transactions)} {noun(len(group.transactions), 'transaction')}, "
        f"{group.money_out:.2f} {group.currency} out, "
        f"{group.money_in:.2f} {group.currency} in\n"
    )


def examples(group: Group) -> str:
    """Return a line for each of the group's three newest transactions."""
    return "".join(_lines(group)[:EXAMPLES])


def _months(group: Group) -> str:
    """Return a line for each month of the group: its money out and in."""
    out: dict[str, Decimal] = defaultdict(Decimal)
    money_in: dict[str, Decimal] = defaultdict(Decimal)
    oldest_first = sorted(group.transactions, key=lambda t: t.transaction_date)
    months = list(dict.fromkeys(f"{t.transaction_date:%m-%Y}" for t in oldest_first))
    for t in oldest_first:
        month = f"{t.transaction_date:%m-%Y}"
        if t.amount < 0:
            out[month] -= t.amount
        else:
            money_in[month] += t.amount
    return "".join(
        f"  {month}  {out[month]:.2f} {group.currency} out, "
        f"{money_in[month]:.2f} {group.currency} in\n"
        for month in months
    )


def _page(group: Group) -> None:
    """Show every transaction of the group, a page at a time; `b` stops."""
    _paged(_lines(group))


def _paged(lines: Sequence[str]) -> None:
    """Write the lines a page at a time; `b` stops."""
    for start in range(0, len(lines), PAGE):
        sys.stdout.write("".join(lines[start : start + PAGE]))
        left = len(lines) - start - PAGE
        if left > 0 and _ask(f"[Enter] {left} more  [b] back: ") == "b":
            return


def _lines(group: Group) -> list[str]:
    """Return a line for each of the group's transactions, newest first."""
    newest = sorted(group.transactions, key=lambda t: t.transaction_date, reverse=True)
    return [
        f"    {t.transaction_date:%d-%m-%Y}  {t.account_id}  "
        f"{paint(f'{t.amount:.2f} {t.currency}', RED if t.amount < 0 else GREEN)}  "
        f"{t.description}\n"
        for t in newest
    ]


class SortNeedsTerminalError(RuntimeError):
    """`budget sort` was started with nobody at a terminal to answer it."""

    def __init__(self) -> None:
        """Say where to run it."""
        super().__init__("budget sort asks questions, so run it at a terminal")


def _answer_with_category(
    profile: Profile, group: Group, category_id: str
) -> Saved | None:
    """Show the draft a category answer makes, and save it if asked."""
    try:
        draft = category_draft(profile, group, category_id)
    except UnknownCategoryError as error:
        sys.stdout.write(f"{error}\n")
        return None
    return _answer_with(profile, draft)


def _answer_with_new_category(profile: Profile, group: Group) -> Saved | None:
    """Ask for the new category's name and group, then show its draft.

    `b` at the group question asks the name again; at the name, it goes
    back to the group's question with nothing written.
    """
    groups = load_configuration(profile).taxonomy.groups
    listed = (
        f" ({', '.join(groups)}, or a new group's ID)"
        if groups
        else (": a new group's ID")
    )
    while True:
        name = _ask_text("Name for the new category, or b back: ")
        if name.casefold() == "b":
            return None
        group_id = _ask(f"Group for it{listed}, or b back: ")
        if group_id in groups:
            new_group = None
            break
        if group_id != "b" and (new_group := _new_group(group_id)) is not None:
            break
    try:
        draft = new_category_draft(profile, group, name, group_id, new_group)
    except UnknownGroupError as error:
        sys.stdout.write(f"{error}\n")
        return None
    return _answer_with(profile, draft)


# How the owner answers which way a new group's money goes.
DIRECTIONS: dict[str, CategoryDirection] = {"1": "expense", "2": "income"}


def _new_group(group_id: str) -> CategoryGroup | None:
    """Ask for a new group's name and direction; `None` on `b` or a bad ID."""
    if group_id != slug(group_id):
        sys.stdout.write(
            f"{group_id} can't be a group ID: use lowercase letters, digits "
            "and dashes.\n"
        )
        return None
    name = _ask_text(f"A new group, {group_id}. Its name, or b back: ")
    if name.casefold() == "b":
        return None
    direction = _ask("Money [1] out  [2] in, or b back: ")
    if direction not in DIRECTIONS:
        return None
    return CategoryGroup(group_id, name, DIRECTIONS[direction])


def _answer_with(profile: Profile, draft: Draft) -> Saved | None:
    """Show what the draft would do, and save it if asked."""
    while True:
        impact = measure(profile, (draft,))
        _show(profile, draft, impact)
        choice = _choose(draft, impact)
        if choice in EDITS:
            draft = EDITS[choice](profile, draft)
            continue
        if choice not in {"1", "3"}:
            return None
        draft = replace(draft, unsure=choice == "3")
        changes = _changes_allowed(impact)
        if changes == "b":
            continue
        if changes == "n":
            return None
        saved = _save_one(profile, draft, impact)
        if saved is not None:
            return saved


def _choose(draft: Draft, impact: Impact) -> str:
    """Ask the draft's menu; one that cannot be saved offers only its edits."""
    refusal = _refusal(draft, impact)
    if not refusal:
        return _ask(SAVE_MENU)
    sys.stdout.write(f"{refusal}, so it can't be saved.\n")
    choice = _ask(REFUSED_MENU)
    return choice if choice in EDITS else "2"


def _save_one(profile: Profile, draft: Draft, impact: Impact) -> Saved | None:
    """Save the draft; `None` when what it does changed, so it is shown again."""
    try:
        saved = save(profile, (draft,), shown=impact)
    except ImpactChangedError as error:
        sys.stdout.write(f"{error}\n")
        return None
    sys.stdout.write(f"Saved. {progress(profile)}\n")
    if saved.backup is not None:
        sys.stdout.write(f"Backup set {saved.backup.name} written\n")
    return saved


def _edit_text(_: Profile, draft: Draft) -> Draft:
    """Ask how the draft's text matches, and the text; `b` keeps it as it is."""
    how = _ask(
        "Match how? [1] contains  [2] starts with  [3] exactly  [4] regex, or b back: "
    )
    if how not in MATCHES:
        return draft
    text = _ask_text("Text, or b back: ")
    if not text or text.casefold() == "b":
        return draft
    if how == "4":
        try:
            re.compile(text, re.IGNORECASE)
        except re.error as error:
            sys.stdout.write(
                f"That regex is not valid ({error}), so the draft keeps its text.\n"
            )
            return draft
    return replace(draft, when=replace(draft.when, **MATCHES[how](text)))


# Each way the text can match: the `when` fields it sets, clearing the others.
MATCHES: Mapping[str, Callable[[str], dict[str, tuple[str, ...]]]] = {
    "1": lambda text: {
        "description_contains": (text,),
        "description_starts_with": (),
        "description_regex": (),
    },
    "2": lambda text: {
        "description_contains": (),
        "description_starts_with": (text,),
        "description_regex": (),
    },
    "3": lambda text: {
        "description_contains": (),
        "description_starts_with": (),
        "description_regex": (f"^{re.escape(text)}$",),
    },
    "4": lambda text: {
        "description_contains": (),
        "description_starts_with": (),
        "description_regex": (text,),
    },
}


def _edit_account(profile: Profile, draft: Draft) -> Draft:
    """Ask which account the rule covers; `any` covers them all."""
    accounts = list(load_configuration(profile).accounts)
    answer = _ask(f"Account ({', '.join(accounts)}, or any), or b back: ")
    if answer == "any":
        return replace(draft, when=replace(draft.when, account=None))
    if answer not in accounts:
        return draft
    return replace(draft, when=replace(draft.when, account=answer))


def _edit_money(_: Profile, draft: Draft) -> Draft:
    """Ask whether the rule covers money in, out, or both."""
    answer = _ask("Money [1] in and out  [2] out only  [3] in only, or b back: ")
    if answer not in SIGNS:
        return draft
    return replace(draft, when=replace(draft.when, amount_sign=SIGNS[answer]))


# The money a rule can cover, by the number that picks it.
SIGNS: Mapping[str, Literal["negative", "positive"] | None] = {
    "1": None,
    "2": "negative",
    "3": "positive",
}
# How the draft shows each: money out is a negative amount.
MONEY = {None: "in and out", "negative": "out only", "positive": "in only"}


def _edit_priority(profile: Profile, draft: Draft) -> Draft:
    """Ask for the rule's priority: the highest priority a transaction matches wins.

    The rules the draft's transactions already match are listed first, so it
    can go above, the same as, or below one of them.
    """
    rules = {rule.rule_id: rule for rule in matching_rules(profile, draft)}
    if rules:
        sys.stdout.write(
            f"{paint('Rules these transactions match:', BOLD)}\n"
            + "".join(
                f"  {rule.rule_id}  priority {rule.priority}  {_summary(rule)}\n"
                for rule in rules.values()
            )
        )
    answer = _ask(
        "Priority (a whole number, or above, same or below and a rule ID), or b back: "
    )
    where, _, rule_id = answer.partition(" ")
    if where in RELATIVE and rule_id in rules:
        return replace(draft, priority=rules[rule_id].priority + RELATIVE[where])
    try:
        return replace(draft, priority=int(answer))
    except ValueError:
        return draft


def _list_changes(profile: Profile, draft: Draft) -> Draft:
    """List every sorted transaction the draft would move, with its rules.

    Twenty at a time; the draft itself stays as it was.
    """
    changed = measure(profile, [draft]).changed
    if not changed:
        sys.stdout.write("It changes no sorted transaction.\n")
    _paged(
        [
            f"  {c.transaction.transaction_date:%d-%m-%Y}  {c.transaction.account_id}  "
            f"{c.transaction.amount:.2f} {c.transaction.currency}  "
            f"{c.transaction.description}  {c.now} ({', '.join(c.now_rules)}) -> "
            f"{c.after} ({', '.join(c.after_rules)})\n"
            for c in changed
        ]
    )
    return draft


# How far from a listed rule's priority each relative answer puts the draft.
RELATIVE: Mapping[str, int] = {"above": 1, "same": 0, "below": -1}


def _summary(rule: Rule) -> str:
    """Say what a rule matches and does: `text contains "Netto" -> groceries`."""
    account = f", account {rule.when.account}" if rule.when.account else ""
    sign = rule.when.amount_sign
    money = f", money {MONEY[sign]}" if sign else ""
    return f"text {_text_match(rule.when)}{account}{money} -> {_outcome(rule)}"


# The draft menu's edits, by the number that picks each.
EDITS: Mapping[str, Callable[[Profile, Draft], Draft]] = {
    "4": _edit_text,
    "5": _edit_account,
    "6": _edit_money,
    "7": _edit_priority,
    "8": _list_changes,
}

SAVE_MENU = (
    "[1] Save  [2] Cancel  [3] Not sure  [4] Text  [5] Account  "
    "[6] Money in/out  [7] Priority  [8] Every change  [b] back: "
)


def _text_match(when: RuleConditions) -> str:
    """Say how a rule's text matches: `contains "Netto"`."""
    if when.description_starts_with:
        return f'starts with "{when.description_starts_with[0]}"'
    if when.description_regex:
        pattern = when.description_regex[0]
        exact = _exact(pattern)
        if pattern == f"^{re.escape(exact)}$":
            return f'is exactly "{exact}"'
        return f'matches regex "{pattern}"'
    return f'contains "{when.description_contains[0]}"'


def _exact(pattern: str) -> str:
    """Return the text an exact match's anchored, escaped regex stands for."""
    return re.sub(r"\\(.)", r"\1", pattern.removeprefix("^").removesuffix("$"))


def _fields(draft: Draft) -> str:
    """Write each field of the draft, marked by where its value came from.

    The text is `[default]` while it is what sort drafted, and `[changed]`
    after; a filter with no value is `[default]`.
    """
    default = _text_match(RuleConditions(description_contains=(draft.group.name,)))
    text = _text_match(draft.when)
    marker = "[default]" if text == default else f"[changed; was {default}]"
    account = draft.when.account
    account_line = f"{account}  [chosen]" if account else "any  [default]"
    sign = draft.when.amount_sign
    money_line = f"{MONEY[sign]}  {'[chosen]' if sign else '[default]'}"
    priority = draft.priority
    priority_line = f"{priority}  {'[chosen]' if priority else '[default]'}"
    return (
        f"  Text: {text}  {marker}\n"
        f"  Account: {account_line}\n"
        f"  Money: {money_line}\n"
        f"  Priority: {priority_line}\n"
    )


# A draft that cannot be saved offers its edits, and no way to save.
REFUSED_MENU = (
    "[2] Cancel  [4] Text  [5] Account  [6] Money in/out  [7] Priority  "
    "[8] Every change  [b] back: "
)


def _changes_allowed(impact: Impact) -> str:
    """Return `y` when the draft may save, `n` when not, `b` to go back.

    A draft that moves no sorted transaction needs no question.
    """
    if not impact.changed:
        return "y"
    answer = _ask("Change sorted transactions too? [y/N, b back]: ")
    if answer == "b":
        return "b"
    return "y" if answer in {"y", "yes"} else "n"


def _show(profile: Profile, draft: Draft, impact: Impact) -> None:
    """Write the draft and what it would do."""
    text = _text_match(draft.when)
    sys.stdout.write(
        f"\n{paint(f'Draft: text {text} -> {_outcome(draft.rule)}', BOLD)}\n"
        + _fields(draft)
        + f"  Sorts {impact.sorted_in_group} of the group's {impact.group_size} "
        f"{noun(impact.group_size, 'transaction')}\n"
        + "".join(
            f"  {count} {'stays' if count == 1 else 'stay'} unknown: {reason}\n"
            for reason, count in impact.still_unknown.items()
        )
        + _changes(profile, impact)
    )


def _refusal(draft: Draft, impact: Impact) -> str:
    """Say why a draft cannot be saved, or return nothing when it can.

    A transfer claim may sort none of its group: it waits for its pair.
    """
    unsorted = sum(change.after == "unknown" for change in impact.changed)
    if unsorted:
        noun = "transaction" if unsorted == 1 else "transactions"
        return f"It would leave {unsorted} sorted {noun} unknown"
    if not impact.sorted_in_group and not isinstance(draft.then, ClaimTransfer):
        return "It sorts none of the group"
    return ""


def _changes(profile: Profile, impact: Impact) -> str:
    """List the sorted transactions a draft would move as cards, if any.

    A card names the account and the categories, never their IDs.
    """
    if not impact.changed:
        return ""
    configuration = load_configuration(profile)
    accounts = configuration.accounts
    categories = configuration.taxonomy.categories

    def named(standing: str) -> str:
        category = categories.get(standing)
        return standing if category is None else category.name

    count = len(impact.changed)
    noun = "transaction" if count == 1 else "transactions"
    return f"  Also changes {count} sorted {noun}:\n" + "".join(
        f"    {c.transaction.transaction_date:%d-%m-%Y}  "
        f"{accounts[c.transaction.account_id].display_name}  "
        f"{c.transaction.amount:.2f} {c.transaction.currency}\n"
        f"    {c.transaction.description}\n"
        f"    Now: {named(c.now)}  After: {named(c.after)}\n"
        for c in impact.changed
    )


class _EndOfInputError(Exception):
    """The person ended the input, which quits as `q` does."""


def _ask(prompt: str) -> str:
    """Read one answer, stripped and folded; the end of input quits."""
    return _ask_text(prompt).casefold()


def _ask_text(prompt: str) -> str:
    """Read one answer as typed, only stripped; the end of input quits."""
    try:
        return input(keys(prompt)).strip()
    except EOFError:
        raise _EndOfInputError from None


def run(profile: Profile) -> None:
    """Show the groups one at a time until the person quits.

    The groups are read again after each answer, so a saved one is gone; a
    skipped one is not asked again in this session.
    """
    if not a_terminal_is_available():
        raise SortNeedsTerminalError
    require_saving_allowed(profile)
    try:
        _sort(profile)
    except _EndOfInputError:
        sys.stdout.write("\n")


@dataclass(frozen=True)
class _Step:
    """One answer in this session: a group skipped, or saved."""

    group_name: str
    saved: Saved | None = None


def _sort(profile: Profile) -> None:
    """Ask about each group in turn until none is left or the person quits."""
    steps: list[_Step] = []
    while True:
        shown = _next_group(profile, steps)
        if shown is None:
            sys.stdout.write("\nNo groups are left to sort.\n")
            return
        group, number, total = shown
        suggestion = _suggestion_for(profile, group)
        sys.stdout.write(
            "\n"
            + heading(group, number, total)
            + examples(group)
            + _suggestion_line(profile, suggestion)
        )
        answer = _ask_about(profile, group, steps, suggestion)
        if answer == "q":
            return
        if answer in {"b", "u"}:
            continue
        step = _answer_group(profile, group, answer)
        if step is not None:
            steps.append(step)


def _next_group(profile: Profile, steps: list[_Step]) -> tuple[Group, int, int] | None:
    """Return the next group to ask about, its number and the total, if any.

    Biggest first, except that what the last saved answer left of its group
    comes straight after it.
    """
    skipped = {s.group_name for s in steps if s.saved is None}
    found = [g for g in groups(profile) if g.name.casefold() not in skipped]
    if not found:
        return None
    last = steps[-1] if steps else None
    if last is not None and last.saved is not None:
        left = last.group_name.casefold()
        found.sort(key=lambda g: g.name.casefold() != left)
    return found[0], len(skipped) + 1, len(skipped) + len(found)


def _suggestion_for(profile: Profile, group: Group) -> Suggestion | None:
    """Return what past answers suggest for the group, if anything."""
    return next(
        (
            item.suggestion
            for item in group_suggestions(profile)
            if item.group.name == group.name
        ),
        None,
    )


def _suggestion_line(profile: Profile, suggestion: Suggestion | None) -> str:
    """Say what the group's suggestion is, and that Enter takes it."""
    if suggestion is None:
        return ""
    name = load_configuration(profile).taxonomy.categories[suggestion.category_id].name
    shown = paint(f"{name} ({int(suggestion.confidence * 100)}% agree)", GREEN)
    return f"  Suggestion: {shown}; Enter takes it\n"


def _ask_about(
    profile: Profile,
    group: Group,
    steps: list[_Step],
    suggestion: Suggestion | None = None,
) -> str:
    """Ask about the group shown; `b` or `u` that does nothing asks again here.

    `b` comes back once it has stepped back to a skipped group, and `u` once
    it has taken back a saved answer.
    """
    moves = {"b": lambda: _back(steps), "u": lambda: _undo(profile, steps)}
    while True:
        answer = _answer(profile, group)
        if answer == "" and suggestion is not None:
            return suggestion.category_id
        if answer not in moves or moves[answer]():
            return answer


def _undo(profile: Profile, steps: list[_Step]) -> bool:
    """Take back the session's last saved answer, and say whether it did.

    Steps after it are dropped too, so its group is the next one asked.
    """
    for index in reversed(range(len(steps))):
        step = steps[index]
        if step.saved is not None:
            try:
                undo(profile, step.saved)
            except ChangedSinceSavedError as error:
                sys.stdout.write(f"{error}\n")
                return False
            del steps[index:]
            sys.stdout.write(f"Took back {step.group_name}. {progress(profile)}\n")
            return True
    sys.stdout.write("No answer saved in this session is left to take back.\n")
    return False


def _answer_group(profile: Profile, group: Group, answer: str) -> _Step | None:
    """Act on one answer about the group; return the step it made, if any."""
    if answer == "s":
        return _Step(group.name.casefold())
    if answer == "l":
        saved = _accept_suggestions(profile)
        return None if saved is None else _Step("the suggestion list", saved)
    if answer == "p":
        saved = _accept_pairs(profile)
        return None if saved is None else _Step("the transfer pairs", saved)
    if answer == "t":
        saved = _answer_with(profile, transfer_draft(profile, group))
    elif answer == "n":
        saved = _answer_with_new_category(profile, group)
    else:
        saved = _answer_with_category(profile, group, answer)
    return None if saved is None else _Step(group.name, saved)


def _accept_suggestions(profile: Profile) -> Saved | None:
    """Tick the suggested groups, best first, and save the ticked ones at once."""
    found = sorted(
        (
            (item.group, suggestion)
            for item in group_suggestions(profile)
            if (suggestion := item.suggestion) is not None
        ),
        key=lambda found: (-found[1].confidence, -len(found[0].transactions)),
    )
    if not found:
        sys.stdout.write("No group has a suggestion.\n")
        return None
    names = load_configuration(profile).taxonomy.categories
    ticked = _tick(
        "Suggestions, best first:",
        [
            f"{group.name} -> {names[s.category_id].name} "
            f"({int(s.confidence * 100)}%, {len(group.transactions)} tx)"
            for group, s in found
        ],
    )
    if not ticked:
        return None
    answers = [(found[i][0], found[i][1].category_id) for i in sorted(ticked)]
    return _accept(profile, category_drafts(profile, answers))


def _accept_pairs(profile: Profile) -> Saved | None:
    """Tick the transfer pairs, and claim both sides of the ticked ones at once.

    Each side's group gets a transfer claim, so the same texts are claimed
    later too.
    """
    pairs = transfer_pairs(profile)
    if not pairs:
        sys.stdout.write("No transfer pairs are among the unknowns.\n")
        return None
    accounts = load_configuration(profile).accounts
    ticked = _tick(
        "Transfer pairs, same day and amount:",
        [
            f"{p.out.transaction_date:%d-%m-%Y}  "
            f"{p.into.amount:.2f} {p.into.currency}  "
            f'{accounts[p.out.account_id].display_name} "{p.out.description}" -> '
            f'{accounts[p.into.account_id].display_name} "{p.into.description}"'
            for p in pairs
        ],
    )
    if not ticked:
        return None
    by_leg = {t.transaction_id: g for g in groups(profile) for t in g.transactions}
    legs = [leg for i in sorted(ticked) for leg in (pairs[i].out, pairs[i].into)]
    chosen = dict.fromkeys(by_leg[leg.transaction_id] for leg in legs)
    return _accept(profile, transfer_drafts(profile, chosen))


def _tick(title: str, lines: Sequence[str]) -> set[int] | None:
    """Show the lines ticked; a number unticks or reticks one.

    Return the ticked lines' indexes on `a`, or `None` on `b`.
    """
    ticked = set(range(len(lines)))
    while True:
        sys.stdout.write(
            f"{paint(title, BOLD)}\n"
            + "".join(
                f"  [{'x' if i in ticked else ' '}] {i + 1}  {line}\n"
                for i, line in enumerate(lines)
            )
        )
        answer = _ask("Number to tick or untick, [a] accept  [b] back: ")
        if answer in {"a", "b"}:
            return ticked if answer == "a" else None
        if answer.isdigit() and 1 <= int(answer) <= len(lines):
            ticked ^= {int(answer) - 1}


def _accept(profile: Profile, drafts: Sequence[Draft]) -> Saved | None:
    """Show what the drafts do together, and save them with one publish."""
    impact = measure(profile, drafts)
    sys.stdout.write(
        f"  Sorts {impact.sorted_in_group} of their {impact.group_size} "
        f"{noun(impact.group_size, 'transaction')}\n" + _changes(profile, impact)
    )
    if any(change.after == "unknown" for change in impact.changed):
        sys.stdout.write(
            "It would leave sorted transactions unknown, so nothing is saved.\n"
        )
        return None
    if _ask("[1] Save  [b] back: ") != "1" or _changes_allowed(impact) != "y":
        return None
    try:
        saved = save(profile, drafts, shown=impact)
    except ImpactChangedError as error:
        sys.stdout.write(f"{error}\n")
        return None
    count = len(drafts)
    sys.stdout.write(f"Saved {count} {noun(count, 'answer')}. {progress(profile)}\n")
    return saved


def _back(steps: list[_Step]) -> bool:
    """Step back to the last skipped group, and say whether it did.

    A saved answer is not stepped over: undo takes it back.
    """
    if not steps:
        return False
    if steps[-1].saved is not None:
        sys.stdout.write(f"{steps[-1].group_name} is saved; u takes it back.\n")
        return False
    steps.pop()
    return True


def _answer(profile: Profile, group: Group) -> str:
    """Ask about the group shown until the answer is one to act on.

    `?` lists the categories and `/text` searches them; a number no category
    has is refused. Each asks again. A category number comes back as its ID.
    """
    while True:
        answer = _ask("[s] skip  [b] back  [h] keys  [q] quit, or a category ID: ")
        if answer == "h":
            sys.stdout.write(keys(KEYS))
            continue
        if answer == "i":
            _page(group)
            continue
        if answer == "m":
            sys.stdout.write(_months(group))
            continue
        if answer == "?" or answer.startswith("/"):
            found = search(profile, answer.removeprefix("/").removeprefix("?"))
            sys.stdout.write("".join(f"{n.line}\n" for n in found))
            continue
        try:
            return category_for(profile, answer)
        except NoSuchNumberError as error:
            sys.stdout.write(f"{error}\n")


# The group question's other keys, which `h` lists.
KEYS = (
    "  [Enter] take the suggestion  [t] transfer  [n] new category\n"
    "  [?] list categories  [/text] find one  [001] pick by number\n"
    "  [i] every transaction  [m] by month  [l] suggestion list\n"
    "  [p] transfer pairs  [u] undo\n"
)


def run_unsure(profile: Profile) -> None:
    """Show the unsure rules one at a time: confirm, skip or quit.

    The list is read again after each answer, so a confirmed rule is gone.
    """
    if not a_terminal_is_available():
        raise SortNeedsTerminalError
    require_saving_allowed(profile)
    try:
        _check_unsure(profile)
    except _EndOfInputError:
        sys.stdout.write("\n")


def _check_unsure(profile: Profile) -> None:
    """Ask about each unsure rule in turn until none is left or the person quits."""
    skipped: set[str] = set()
    while True:
        found = [u for u in unsure_rules(profile) if u.rule.rule_id not in skipped]
        if not found:
            sys.stdout.write("\nNo unsure answers are left.\n")
            return
        item = found[0]
        number, total = len(skipped) + 1, len(skipped) + len(found)
        sys.stdout.write(_unsure_heading(item, number, total))
        answer = _ask("[c] confirm  [s] skip  [q] quit, or a category ID: ")
        if answer == "q":
            return
        if answer == "s":
            skipped.add(item.rule.rule_id)
        else:
            _settle(profile, item.rule.rule_id, answer)


def _settle(profile: Profile, rule_id: str, answer: str) -> None:
    """Confirm the rule, or change its category, and say what came of it."""
    try:
        if answer == "c":
            confirm(profile, rule_id)
            return
        change(profile, rule_id, answer)
    except (UnknownCategoryError, RuleNotEditableError) as error:
        sys.stdout.write(f"{error}\n")
        return
    sys.stdout.write(f"Saved. {progress(profile)}\n")


def _unsure_heading(item: UnsureRule, number: int, total: int) -> str:
    """Name the rule, what it files, and how much it sorts."""
    rule = item.rule
    condition = ", ".join(
        f'text contains "{text}"' for text in rule.when.description_contains
    )
    noun = "transaction" if item.transactions == 1 else "transactions"
    return (
        f"\nUnsure {number} of {total}: {rule.rule_id}, "
        f"{condition or 'its conditions'} -> {_outcome(rule)}\n"
        f"  {item.transactions} {noun}, {item.money_out:.2f} DKK out\n"
    )


def _outcome(rule: Rule) -> str:
    """Say what the rule files its transactions as."""
    if isinstance(rule.then, AssignCategory):
        return rule.then.category_id
    return "a transfer" if isinstance(rule.then, ClaimTransfer) else "an adjustment"
