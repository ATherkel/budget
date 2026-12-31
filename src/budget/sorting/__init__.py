# Copyright 2026 Therkel
"""Interactive classification of published unknown transactions."""

import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal

from budget.inputs import Taxonomy
from budget.inputs.rules import normalized
from budget.inputs.taxonomy import UNCATEGORISED_TYPES
from budget.profiles import Profile
from budget.silver import Transaction
from budget.sorting.draft import Draft, preview, quote
from budget.sorting.editui import describe, edit, priority
from budget.sorting.impact import Impact, example, impact
from budget.sorting.pairs import Pair, candidates, select
from budget.sorting.progress import monthly, progress
from budget.sorting.saving import save
from budget.sorting.state import State, read_state
from budget.sorting.terminal import ask, colors, pages, say, style


def suggest(group: list[Transaction], taxonomy: Taxonomy) -> str:
    """Prefer the most common specific bank label that names one category."""
    for labels in (
        [t.bank_subcategory for t in group],
        [t.bank_category for t in group],
    ):
        counts = Counter(label.strip().casefold() for label in labels if label)
        counts.pop("ukategoriseret", None)
        for label, _ in counts.most_common():
            matches = [
                k
                for k, c in taxonomy.categories.items()
                if label in {k.casefold(), c.name.casefold()}
            ]
            if len(matches) == 1:
                return matches[0]
    return ""


def choose(text: str, taxonomy: Taxonomy) -> str:
    """Resolve an ID before its number and retain file order for search."""
    categories = taxonomy.categories
    if text in categories:
        return text
    if text.isdecimal():
        if len(text) <= max(3, len(str(len(categories)))) and 1 <= int(text) <= len(
            categories
        ):
            return list(categories)[int(text) - 1]
        say(f"Invalid number. Choose 1 to {len(categories)} or ? to list categories.")
        return ""
    for i, (key, cat) in enumerate(categories.items(), 1):
        if text == "?" or text.casefold() in f"{key} {cat.name}".casefold():
            say(f"{i:03} {key}  {cat.name}  [{cat.group_id}]")
    return ""


def slug(name: str, used: Mapping[str, object]) -> str:
    """Pick an unused durable ID without changing the displayed name."""
    base = re.sub("[^a-z0-9]+", "-", name.casefold()).strip("-") or "new"
    key = base
    index = 1
    while key in used or key in UNCATEGORISED_TYPES:
        index += 1
        key = f"{base}-{index}"
    return key


def new_category(text: str, taxonomy: Taxonomy) -> Draft | None:
    """Collect a name, existing or new group, and any new direction."""
    while True:
        name = ask("Category name (b back)")
        if name.casefold() == "b":
            return None
        if not name:
            continue
        category = slug(name, taxonomy.categories)
        choice = choose_group(taxonomy)
        if choice:
            group_id, extra = choice
            category_block = (
                f"\n[category.{category}]\nname = {quote(name)}\n"
                f"group = {quote(group_id)}\n"
            )
            return Draft(text, category, extra + category_block)


def choose_group(taxonomy: Taxonomy) -> tuple[str, str] | None:
    """Return a group ID and any new group definition."""
    for key, group in taxonomy.groups.items():
        say(f"{key}  {group.name}  {group.direction}")
    while True:
        title = ask("Group ID or new group name (b back)")
        if title.casefold() == "b":
            return None
        if not title:
            continue
        for key, group in taxonomy.groups.items():
            if title in (key, group.name):
                return key, ""
        direction = ask("Direction income or expense (b back)").casefold()
        if direction == "b":
            continue
        if direction not in {"income", "expense"}:
            say("Choose income or expense.")
            continue
        key = slug(title, taxonomy.groups)
        return key, (
            f"\n[group.{key}]\nname = {quote(title)}\ndirection = {quote(direction)}\n"
        )


def answer_draft(
    answer: str, text: str, taxonomy: Taxonomy, suggestion: str
) -> Draft | None:
    """Resolve the outcome without writing anything."""
    if answer.casefold() == "t":
        return Draft(text, "")
    if answer.casefold() == "n":
        return new_category(text, taxonomy)
    category = choose(answer, taxonomy) if answer else suggestion
    return Draft(text, category) if category else None


def show_group(state: State, group: list[Transaction]) -> None:
    """Show the question and its examples."""
    sums: dict[str, Decimal] = defaultdict(Decimal)
    for row in group:
        sums[row.currency] += row.amount
    say(
        style(f"{normalized(group[0].description)}  {len(group)} transactions  ", 1)
        + "  ".join(f"{v} {k}" for k, v in sums.items())
    )
    conflicts = [
        r for r in group if state.reviews.get(r.transaction_id) == "rule-conflict"
    ]
    if conflicts:
        keys = sorted(
            {
                key
                for row in conflicts
                for key in state.gold[row.transaction_id].classification.rule_ids
            }
        )
        say(
            f"Equal priority conflict holds {len(conflicts)} transactions. "
            "Rules disagree: " + ", ".join(keys)
        )
    for row in group[:3]:
        say(example(row))


class Session:
    """Hold only the current publication and reversible answers in memory."""

    def __init__(self, profile: Profile) -> None:
        """Open one session without keeping a lock between prompts."""
        self.state = read_state(profile)
        self.history: list[tuple[str, dict[str, bytes], dict[str, bytes]]] = []
        self.focus = ""
        self.skipped: list[str] = []

    def undo(self) -> None:
        """Restore one whole answer and reopen the same group."""
        if not self.history:
            say("Nothing to undo.")
            return
        key, before, after = self.history[-1]
        if self.state.files != after or save(self.state, before, undo=True) is not None:
            say("Cannot undo. Household files changed externally.")
            return
        self.history.pop()
        if key in self.skipped:
            self.skipped.remove(key)
        self.focus = key
        self.state = read_state(self.state.profile)
        say("Undone.")

    def outcome(self, draft: Draft) -> Draft:
        """Change only the outcome, retaining all chosen conditions."""
        taxonomy = self.state.inputs.configuration.taxonomy
        while True:
            key = ask("Category ID, number, ? list, n new, t transfer, b back")
            if key.casefold() == "b":
                return draft
            other = answer_draft(key, draft.text, taxonomy, "")
            if other:
                return replace(
                    draft,
                    category=other.category,
                    taxonomy=other.taxonomy,
                    previous={
                        **draft.previous,
                        "outcome": draft.category or "transfer claim",
                    },
                )

    def revise(self, draft: Draft, action: str, changes: Impact) -> Draft:
        """Keep all edits in the draft."""
        if action == "4":
            return self.outcome(draft)
        if action == "5":
            return priority(draft, changes.overlaps)
        if action == "6":
            pages(changes.details)
            return draft
        return edit(draft, action, self.state)

    def confirm(self, changes: Impact) -> bool:
        """Get separate consent before changing any already sorted row."""
        return (
            not changes.protected
            or ask("Change already sorted transactions? y confirm, b back").casefold()
            == "y"
        )

    def review(self, draft: Draft) -> None:
        """Allow explicit Save or return without changing household files."""
        while True:
            plan = preview(self.state, draft)
            describe(draft, plan.config.taxonomy)
            changes = impact(self.state, plan, self.focus, draft.selected)
            allowed = changes.show()
            options = (
                "" if draft.batch else "1 text, 2 account, 3 direction, 4 outcome, "
            )
            action = ask(options + "5 priority, 6 inspect, 7 Save, b cancel").casefold()
            if draft.batch and action in {"1", "2", "3", "4"}:
                continue
            if action == "b":
                return
            if action != "7":
                draft = self.revise(draft, action, changes)
                continue
            if not allowed or not self.confirm(changes):
                continue
            fresh = save(self.state, plan.files)
            if fresh is None:
                self.history.append((self.focus, self.state.files, plan.files))
                self.state = read_state(self.state.profile)
                return
            say(
                "Another writer changed this household. Nothing saved. "
                "Review the refreshed preview."
            )
            self.state = fresh

    def groups(self) -> tuple[dict[str, list[Transaction]], list[Pair]]:
        """Offer one question, including undo after the last answer."""
        groups: dict[str, list[Transaction]] = defaultdict(list)
        for row in self.state.rows:
            if self.state.gold[row.transaction_id].transaction_type == "unknown":
                groups[normalized(row.description)].append(row)
        pairs = candidates([r for rows in groups.values() for r in rows])
        waiting = {
            k
            for k, rows in groups.items()
            if all(
                self.state.reviews.get(r.transaction_id) == "unmatched-transfer"
                for r in rows
            )
        }
        progress(self.state, sum(len(groups[k]) for k in waiting))
        for key in waiting.union(self.skipped):
            groups.pop(key, None)
        return groups, pairs

    def turn(self) -> None:
        """Present the highest-ranked group and dispatch one command."""
        groups, pairs = self.groups()
        taxonomy = self.state.inputs.configuration.taxonomy
        suggestion = ""
        if groups:
            likely = {normalized(r.description) for pair in pairs for r in pair}
            if self.focus not in groups:
                self.focus = max(
                    groups,
                    key=lambda k: (k in likely, sum(abs(r.amount) for r in groups[k])),
                )
            if self.focus in likely:
                say("Possible transfer. Use p to review pairs.")
            group = groups[self.focus]
            show_group(self.state, group)
            suggestion = suggest(group, taxonomy)
            if suggestion:
                say(style(f"Suggested {suggestion} (Enter)", 32))
        answer = ask(
            (
                "Category ID, number, search, ? list, n new, t transfer, "
                "i inspect, s skip, "
                if groups
                else ""
            )
            + "b back, m months, p pairs, u undo, q quit"
        )
        self.command(answer, groups, pairs, suggestion)

    def back(self) -> None:
        """Revisit a skip or explain how to reverse a save."""
        if self.skipped:
            self.focus = self.skipped.pop()
        else:
            say("No skipped groups. Use u to undo a save.")

    def command(
        self,
        answer: str,
        groups: dict[str, list[Transaction]],
        pairs: list[Pair],
        suggestion: str,
    ) -> None:
        """Handle navigation without opening a draft."""
        key = answer.casefold()
        if key == "m":
            monthly(self.state)
        elif key == "s" and groups:
            self.skipped.append(self.focus)
            say("Skipped for this session.")
        elif key == "i" and groups:
            pages([example(r) for r in groups[self.focus]])
        elif key == "b":
            self.back()
        elif key == "u":
            self.undo()
        elif answer.casefold() == "p":
            batch = select(pairs)
            if batch:
                self.review(batch)
        elif groups:
            draft = answer_draft(
                answer, self.focus, self.state.inputs.configuration.taxonomy, suggestion
            )
            if draft:
                self.review(draft)


def sort(profile: Profile, environ: Mapping[str, str]) -> int:
    """Ask about current Gold, accepting EOF as quit."""
    session = Session(profile)
    try:
        with colors(environ):
            while True:
                session.turn()
    except EOFError:
        return 0
