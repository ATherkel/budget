# Copyright 2026 Therkel
"""The `sort` conversation at the terminal: each group, its question and answer."""

import os
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Final, NamedTuple

from budget.backups import require_backup_allowed
from budget.codeversion import require_committed_code
from budget.inputs.rules import fold
from budget.profiles import PRODUCTION_PROFILE_NAME, Profile
from budget.sorting.cards import transaction_card
from budget.sorting.colour import (
    colouring,
    heading,
    key,
    keys,
    money,
    suggested,
)
from budget.sorting.disclosure import listed
from budget.sorting.draft import classify
from budget.sorting.grouping import (
    UnknownGroup,
    conflicts,
    unknown_groups,
    unpaired_claims,
)
from budget.sorting.menus import BACK, browse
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
    suggest_transfer,
    taxonomy,
)


class Offered(NamedTuple):
    """The categories an answer can name: by group, and each one's number."""

    listed: Listed
    numbered: Mapping[str, int]


_EXAMPLES: Final = 3
_ASK: Final = (
    "[t] transfer  [n] new category  [s] skip  [b] back  [u] undo  [i] inspect  "
    "[m] months  "
    "[?] category list  [q] quit  or type a word to search: "
)
CATEGORY_LIST_NAME: Final = "budget-categories.md"
# The key that takes back the latest answer saved.
_UNDO: Final = "u"
_COMMANDS: Final = frozenset({"q", "s", "i", "m", "?", "t", "n", "p", BACK, _UNDO})
# How many transaction cards one page of `i` shows: each takes four lines.
_CARD_PAGE: Final = 3
# A search shows no more matches than one can read at a glance.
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
    unpaired = len(unpaired_claims(profile))
    if unpaired:
        say(
            f"{unpaired} transactions are marked as transfer but not paired yet: "
            "run budget review --kind unmatched-transfer (or ambiguous-transfer) "
            "to see why."
        )


def _converse(profile: Profile) -> None:
    """Ask about each group, the most money first, until none is left or `q`."""
    skipped = _Skipped()
    # Silver never changes while sorting: only rules and Gold do.
    labels = bank_labels(profile)
    # The group `b` or `u` asks again, before any other.
    reopened: UnknownGroup | None = None
    answers = _Answers()
    while True:
        group = _next_group(profile, skipped.keys, reopened or answers.last)
        reopened = None
        if group is None:
            say("No group is left to sort.")
            return
        document = taxonomy(profile)
        listed = categories(document)
        offered = Offered(listed, numbers(document))
        _show(group, conflicts(profile))
        suggestion = suggest_transfer(group) or suggest(group, labels, listed)
        answer = _ask(suggestion, offered)
        if answer is None:
            say("")
            continue
        if answer == "q":
            return
        if answer == "s":
            skipped.skip(group)
        elif answer == BACK:
            reopened = skipped.back() or _none_skipped()
        elif answer == _UNDO:
            reopened = answers.undo(profile)
        else:
            _answer(profile, group, answer, offered, answers)
            answers.note(group)


class _Answers:
    """The group last answered, and each save, which `u` takes back in turn."""

    def __init__(self) -> None:
        """Start with nothing answered."""
        # The group last answered: what a narrowed rule left of it is asked next.
        self.last: UnknownGroup | None = None
        # Every save, latest last, as `draft` and `pairs` add them.
        self.journal: list[Saved] = []
        # For each save: its group, and the group answered before it.
        self._groups: list[tuple[UnknownGroup, UnknownGroup | None]] = []

    def note(self, group: UnknownGroup) -> None:
        """Mark `group` as answered last, and each save since as about it."""
        saved = len(self.journal) - len(self._groups)
        self._groups += [(group, self.last)] * saved
        self.last = group

    def undo(self, profile: Profile) -> UnknownGroup | None:
        """Take back the latest save; return its group, or `None` if none was.

        The group answered before it is the last answered again, so a group
        a narrowed rule left is asked again as what that rule left.
        """
        undo(profile, self.journal)
        if len(self.journal) < len(self._groups):
            group, self.last = self._groups.pop()
            return group
        return None


def _none_skipped() -> None:
    """Say `b` has no skipped group to ask again; the same group is asked."""
    say("No skipped group to go back to; u undoes the last answer saved.")


class _Skipped:
    """The groups skipped, which `b` asks again in turn, latest first."""

    def __init__(self) -> None:
        """Start with none skipped."""
        self._groups: list[UnknownGroup] = []

    @property
    def keys(self) -> frozenset[str]:
        """The keys of the groups skipped, which are not asked."""
        return frozenset(group.key for group in self._groups)

    def skip(self, group: UnknownGroup) -> None:
        """Skip a group, until `b` asks it again."""
        self._groups.append(group)

    def back(self) -> UnknownGroup | None:
        """Take back the latest skip and return its group, or `None` with none."""
        return self._groups.pop() if self._groups else None


def _rest(group: UnknownGroup, answered: UnknownGroup | None) -> bool:
    """Say whether the group is what a saved rule left of the group answered."""
    return (
        answered is not None
        and group.key == answered.key
        and len(group.transactions) < len(answered.transactions)
    )


def _next_group(
    profile: Profile, skipped: Collection[str], answered: UnknownGroup | None
) -> UnknownGroup | None:
    """Return the group to ask next: what is left of the one answered, if any.

    Otherwise the first not skipped; a group only of claims waiting for
    their other leg is not asked, since no answer can pair them.
    """
    unpaired = unpaired_claims(profile)
    left = [
        each
        for each in unknown_groups(profile)
        if each.key not in skipped
        and not {t.transaction_id for t in each.transactions} <= unpaired
    ]
    last = None if answered is None else answered.key
    return next((g for g in left if g.key == last), next(iter(left), None))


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
    answer: str,
    offered: Offered,
    answers: "_Answers",
) -> None:
    """Show the list or the month table asked for, or classify the group.

    A save is added to the answers' journal, which `u` takes back from.
    """
    journal = answers.journal
    if answer == "?":
        _open_category_list(offered)
    elif answer == "i":
        cards = [
            "\n".join(transaction_card(t, group.currencies[t.account_id]))
            for t in group.transactions
        ]
        browse("TRANSACTIONS", cards, "Transactions: ", size=_CARD_PAGE)
    elif answer == "m":
        for line in month_table(profile):
            say(line)
    elif answer == "p":
        accept_pairs(profile, journal)
    else:
        remainder = _rest(group, answers.last)
        classify(profile, group, answer, journal=journal, remainder=remainder)
        return
    say("")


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
    ids = {category_id for _, members in listed for category_id, _ in members}
    if answer in _COMMANDS or answer in ids:
        return answer
    if not answer:
        return None
    if answer.isascii() and answer.isdecimal():
        return _numbered(answer, numbered, ids)
    _search(answer, listed, numbered)
    return None


def _numbered(
    answer: str, numbered: Mapping[str, int], ids: Collection[str]
) -> str | None:
    """Return the ID of the listed category with the number typed, or say none has it.

    A category the list leaves out keeps its number, so the others' stay
    put, but cannot be picked by it.
    """
    # Compared as text: int() refuses a few thousand digits.
    by_number = {
        str(number): category_id
        for category_id, number in numbered.items()
        if category_id in ids
    }
    if answer.lstrip("0") in by_number:
        return by_number[answer.lstrip("0")]
    say(f"No category has number {answer}. Type ? for the list.")
    return None


def _search(answer: str, listed: Listed, numbered: Mapping[str, int]) -> None:
    """Show the categories whose ID or name holds the word, with their numbers."""
    matches = [
        (category_id, name)
        for _, members in listed
        for category_id, name in members
        if fold(answer) in fold(category_id) or fold(answer) in fold(name)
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
