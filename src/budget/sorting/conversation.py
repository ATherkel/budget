# Copyright 2026 Therkel
"""The `sort` conversation at the terminal: each group, its question and answer."""

import os
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Final, NamedTuple

from budget.backups import require_backup_allowed
from budget.codeversion import require_committed_code
from budget.inputs.rules import fold
from budget.profiles import PRODUCTION_PROFILE_NAME, Profile
from budget.sorting.cards import listed, transaction_card
from budget.sorting.draft import classify
from budget.sorting.grouping import (
    Queue,
    UnknownGroup,
    published,
    queue,
    waiting,
)
from budget.sorting.menus import (
    BACK,
    colouring,
    heading,
    key,
    keys,
    money,
    paged,
    suggested,
)
from budget.sorting.pairs import accept_pairs
from budget.sorting.reports import INDENT, month_table, say
from budget.sorting.saving import Saved, undo
from budget.sorting.suggestion import (
    Listed,
    Suggestion,
    bank_labels,
    categories,
    numbers,
    suggest,
    taxonomy,
)


class Offered(NamedTuple):
    """The categories an answer can name: by group, and each one's number."""

    listed: Listed
    numbered: Mapping[str, int]


_EXAMPLES: Final = 3
_ASK: Final = (
    "[t] transfer  [n] new category  [s] skip  [b] back  [u] undo  [i] inspect  "
    "[m] months  [?] category list  [q] quit  or type a word to search: "
)
CATEGORY_LIST_NAME: Final = "budget-categories.md"
_COMMANDS: Final = frozenset("qsim?tnpbu")
_MATCHES: Final = 8


def open_in_default_app(path: Path) -> None:
    """Open a file in the operating system's default app for it.

    The one place `sort` reaches outside the terminal, so tests replace it.
    """
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - the household's own file, its own app
    else:
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.run([opener, str(path)], check=False)  # noqa: S603


def sort_unknowns(profile: Profile, *, colour: bool = False) -> None:
    """Hold the sorting conversation over the current publication's unknowns.

    The input ending quits, as `q` does: every answer is published as it is
    given, so nothing is left to undo. Production refuses uncommitted code,
    and what a backup would refuse, before anything is asked, as `budget
    rebuild` does.
    """
    require_committed_code(profile)
    if profile.name == PRODUCTION_PROFILE_NAME:
        require_backup_allowed(profile)
    try:
        with colouring(on=colour):
            _converse(profile)
    except EOFError:
        say("")
    unpaired = len(waiting(published(profile)[2]))
    if unpaired:
        say(
            f"{unpaired} transactions are marked as transfer but not paired yet: "
            "run budget review --kind unmatched-transfer (or ambiguous-transfer) "
            "to see why."
        )


class Answer(NamedTuple):
    """Undo restores both the files and the context of a narrowed group."""

    saved: Saved
    group: UnknownGroup


def _converse(profile: Profile) -> None:
    labels = bank_labels(profile)
    skipped: list[str] = []
    history: list[Answer] = []
    focus = None
    while True:
        view = queue(profile, history[-1].group if history else None)
        group = view.next_group(skipped, focus)
        if group is None:
            say("No group is left to sort.")
            return
        focus = group.key
        document = taxonomy(profile)
        offered = Offered(categories(document), numbers(document))
        _show(group, view.conflicts)
        answer = _ask(suggest(group, labels, offered.listed), offered)
        if answer == "q":
            return
        if answer == "s":
            skipped.append(group.key)
        elif answer == BACK:
            focus = _back(skipped, focus)
        elif answer == "u":
            focus = _undo(profile, history, focus)
        elif saved := _answer(profile, group, answer, offered, view):
            history.append(Answer(saved, group))


def _undo(profile: Profile, history: list[Answer], focus: str) -> str:
    if not history:
        say("No answer saved this session is left to undo.")
    elif undo(profile, history[-1].saved):
        return history.pop().group.key
    return focus


def _back(skipped: list[str], focus: str) -> str:
    if skipped:
        return skipped.pop()
    say("No skipped group to go back to; u undoes the last answer saved.")
    return focus


def _show(group: UnknownGroup, conflicts: Mapping[str, tuple[str, ...]]) -> None:
    """Show a group: its text, size and sum, what an answer covers, and examples.

    The answer becomes a rule, so it also covers later transactions that
    normalise to the same text. A group that rules disagree about says so,
    since it is unknown for another reason than having no rule.
    """
    count = len(group.transactions)
    noun = "transaction" if count == 1 else "transactions"
    sums = " and ".join(
        f"{total:,} {currency}" for currency, total in sorted(group.sums.items())
    )
    covers = "this one" if count == 1 else f"all {count}"
    say(heading(f'"{group.key}": {count} {noun}, {sums} in total'))
    # Rules also test accounts, amounts and dates, so each member is asked.
    held = Counter(
        conflicts[t.transaction_id]
        for t in group.transactions
        if t.transaction_id in conflicts
    )
    for rule_ids, members in held.items():
        which = "them" if members == count else f"{members} of them"
        say(
            f"Unknown because rules {listed(rule_ids)} match {which} at the same "
            "priority and disagree."
        )
    text = "exactly this text" if group.exact else "this text"
    say(f"Your answer applies to {covers}, and to future ones with {text}.")
    say("For example:")
    for example in group.transactions[:_EXAMPLES]:
        say(
            f"{INDENT}{example.transaction_date}  {example.account_id}  "
            f"{money(example.amount)}  {example.description}"
        )


def _ask(
    suggestion: Suggestion | None,
    offered: Offered,
) -> str | None:
    """Offer the suggestion, if any, ask once, and return what the answer names.

    An empty answer takes the suggestion; with none, it asks again.
    """
    asked = keys(_ASK)
    if suggestion is not None:
        say(suggested(f"Suggested: {suggestion.name} ({suggestion.label})"))
        # Only a transfer pair suggests a transfer, and pairs are asked first.
        pairs = f"{key('p')} pairs  " if suggestion.category_id == "t" else ""
        asked = f"{key('Enter')} {suggestion.name}  {pairs}{asked}"
    say("")
    typed = input(asked).strip()
    if not typed and suggestion is not None:
        return suggestion.category_id
    return _resolve(typed, offered)


def _answer(
    profile: Profile,
    group: UnknownGroup,
    answer: str | None,
    offered: Offered,
    view: Queue,
) -> Saved | None:
    if answer == "?":
        _open_category_list(offered)
    elif answer == "i":
        cards = [
            "\n".join(transaction_card(t, group.currencies[t.account_id]))
            for t in group.transactions
        ]
        paged("TRANSACTIONS", cards, "Transactions: ", size=3, mode="inspect")
    elif answer == "m":
        say(*month_table(profile))
    elif answer == "p":
        return accept_pairs(profile, view)
    elif answer:
        return classify(profile, group, answer, remainder=view.is_remainder(group))
    say("")
    return None


def _open_category_list(offered: Offered) -> None:
    """Write the categories to a temporary file and open it, or say there are none.

    Each group's name heads its categories, each with its number, name and
    ID, so the list is read beside the terminal instead of filling it.
    """
    if not offered.listed:
        say("No categories yet: type n to add one")
        return
    lines = ["# Categories"]
    for group_name, members in offered.listed:
        lines += ["", f"## {group_name}", ""]
        lines += [
            f"- [{offered.numbered[category_id]:03}] {name} ({category_id})"
            for category_id, name in members
        ]
    path = Path(tempfile.gettempdir()) / CATEGORY_LIST_NAME
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    open_in_default_app(path)
    say(
        "Opened the category list in your editor. "
        "Type a number from it, a word to search, or an id."
    )


def _resolve(answer: str, offered: Offered) -> str | None:
    """Return the command or category ID an answer names, or `None` to ask again.

    A number picks the category with that number in the list, which a search
    shows too; any other text that is no command and no category ID searches.
    """
    listed, numbered = offered
    choices = {i: name for _, members in listed for i, name in members}
    if answer in _COMMANDS or answer in choices:
        return answer
    if not answer:
        return None
    if answer.isascii() and answer.isdecimal():
        for i in choices:
            if str(numbered[i]) == answer.lstrip("0"):
                return i
        say(f"No category has number {answer}. Type ? for the list.")
        return None
    _search(answer, choices, numbered)
    return None


def _search(answer: str, choices: dict[str, str], numbered: Mapping[str, int]) -> None:
    word = fold(answer)
    matches = [
        (i, name)
        for i, name in choices.items()
        if word in fold(i) or word in fold(name)
    ]
    more = len(matches) - _MATCHES
    matches = matches[:_MATCHES]
    if not matches:
        say(f'No category matches "{answer}".')
        return
    say(f'Matches for "{answer}":')
    for category_id, name in matches:
        say(f"{INDENT}[{numbered[category_id]:03}] {name} ({category_id})")
    if more > 0:
        say(f"{INDENT}and {more} more: type more of the word")
