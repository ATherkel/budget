# Copyright 2026 Therkel
"""Show direct matches separately from the classification changes they cause."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from budget.gold.classification import matches
from budget.gold.models import GoldTransaction
from budget.inputs.rules import Rule, normalized
from budget.silver import Transaction
from budget.sorting.draft import Preview
from budget.sorting.state import State, review_kinds
from budget.sorting.terminal import say, style


def example(row: Transaction) -> str:
    """Show an operator-readable transaction."""
    amount = style(f"{row.amount} {row.currency}", 31 if row.amount < 0 else 32)
    return f"{row.transaction_date} {row.account_id} {amount} {row.description}"


def totals(rows: list[Transaction]) -> str:
    """Keep inflows and outflows separate in each currency."""
    sums: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for row in rows:
        sums[row.currency, "out" if row.amount < 0 else "in"] += row.amount
    return "  ".join(
        f"{sign} {amount} {currency}"
        for (currency, sign), amount in sorted(sums.items())
    )


def change(before: GoldTransaction, after: GoldTransaction, old: str, new: str) -> str:
    """Ignore lineage-only changes but detect transfers changing counterpart."""
    if old == new and before.transfer_group_id == after.transfer_group_id:
        return "Unchanged"
    if before.transaction_type == "unknown":
        return "Newly sorted"
    return "Made unknown" if after.transaction_type == "unknown" else "Reclassified"


@dataclass
class Impact:
    """An explanation of the proposed publication."""

    ineffective: set[str] = field(default_factory=set)
    inside: int = 0
    outside: int = 0
    overlaps: dict[str, int] = field(default_factory=dict)
    details: list[str] = field(default_factory=list)
    protected: list[str] = field(default_factory=list)
    effects: dict[str, list[Transaction]] = field(
        default_factory=lambda: defaultdict(list)
    )
    reasons: Counter[str] = field(default_factory=Counter)

    def direct(
        self,
        state: State,
        row: Transaction,
        added: list[Rule],
        issue: str | None,
        *,
        inside: bool,
    ) -> None:
        """Count overlaps only for rules actually matching this row."""
        unknown = state.gold[row.transaction_id].transaction_type == "unknown"
        if inside and unknown:
            self.inside += 1
        else:
            self.outside += 1
        overlaps = {
            k: r.priority
            for k, r in state.inputs.configuration.rules.items()
            if matches(r.when, row)
        }
        self.overlaps.update(overlaps)
        if not row.amount:
            self.reasons["Zero amounts have no direction. This"] += 1
        if overlaps and max(overlaps.values()) > added[0].priority and unknown:
            self.reasons["A higher priority rule wins and"] += 1
        if issue == "ambiguous-transfer":
            self.reasons["More than one competing transfer match"] += 1
        if issue == "rule-conflict":
            self.reasons["Equal priority conflict"] += 1

    def assess(
        self,
        state: State,
        after: GoldTransaction,
        issue: str | None,
        effect: str,
        *,
        inside: bool,
    ) -> str:
        """Require each proposed rule to contribute to the selected answer."""
        if is_waiting(state, after.transaction_id, issue):
            effect = "Waiting for another transfer leg"
        if inside and effect in {"Newly sorted", "Waiting for another transfer leg"}:
            self.ineffective.difference_update(after.classification.rule_ids)
        return effect

    def record(
        self,
        row: Transaction,
        before: GoldTransaction,
        after: GoldTransaction,
        effect: str,
        line: str,
    ) -> None:
        """Show protected changes apart from the complete inspection list."""
        self.effects[effect].append(row)
        ids = ", ".join(
            dict.fromkeys(
                (*before.classification.rule_ids, *after.classification.rule_ids)
            )
        )
        note = " (manual decision)" if after.classification.source == "manual" else ""
        self.details.append(f"{effect}  {line}{note}  rules {ids or '-'}")
        if effect in {"Made unknown", "Reclassified"}:
            self.protected.append(line)

    def show(self) -> bool:
        """Return whether this draft can be saved."""
        say(f"Direct matches in group {self.inside}  Outside group {self.outside}")
        for key, value in self.overlaps.items():
            say(f"Overlap {key} priority {value}")
        for effect, rows in self.effects.items():
            say(f"{effect} {len(rows)}  {totals(rows)}")
        if "Newly sorted" not in self.effects:
            say("Newly sorted 0")
        if self.protected:
            say("Changes to already sorted transactions")
            for line in self.protected:
                say(line)
        for reason, count in self.reasons.items():
            say(f"{reason} holds {count} transactions.")
        if not self.inside:
            say("No matching transaction in this group.")
        elif self.ineffective:
            say("At least one rule would leave its entire selection unchanged.")
        if self.reasons or self.ineffective or not self.inside:
            say("Cannot apply this answer. Revise the match, outcome or priority.")
            return False
        return True


def is_waiting(state: State, tid: str, issue: str | None) -> bool:
    """Check if this leg newly needs its counterpart."""
    return (
        issue == "unmatched-transfer"
        and state.reviews.get(tid) != "unmatched-transfer"
        and state.gold[tid].transaction_type == "unknown"
    )


def match_label(tid: str, group: frozenset[str], *, direct: bool) -> str:
    """Distinguish a changed counterpart from rows the text itself matches."""
    if not direct:
        return "Indirect change"
    return "In group" if tid in group else "Outside group"


def unknown_group(state: State, focus: str) -> frozenset[str]:
    """Keep the same membership in the counts and the inspection list."""
    return frozenset(
        tid
        for tid, row in state.gold.items()
        if row.transaction_type == "unknown" and normalized(row.description) == focus
    )


def impact(state: State, plan: Preview, focus: str, selected: frozenset[str]) -> Impact:
    """Compare current and previewed Gold including indirect changes."""
    result = Impact()
    rules = state.inputs.configuration.rules
    added = [r for k, r in plan.config.rules.items() if k not in rules]
    result.ineffective = {rule.rule_id for rule in added}
    categories = {a.transaction_id: a.category_id for a in plan.after.allocations}
    issues = review_kinds(plan.after.review_items)
    facts = {row.transaction_id: row for row in state.rows}
    group = selected or unknown_group(state, focus)
    for after in plan.after.transactions:
        tid = after.transaction_id
        row = facts[tid]
        before = state.gold[tid]
        old = f"{before.transaction_type} {state.categories.get(tid, '')}".strip()
        new = f"{after.transaction_type} {categories.get(tid, '')}".strip()
        effect = change(before, after, old, new)
        direct = any(matches(rule.when, row) for rule in added)
        if direct:
            inside = tid in group
            result.direct(state, row, added, issues.get(tid), inside=inside)
            effect = result.assess(state, after, issues.get(tid), effect, inside=inside)
        if direct or effect != "Unchanged":
            label = match_label(tid, group, direct=direct)
            line = f"{label}  {example(row)}  Now {old}  After {new}"
            result.record(row, before, after, effect, line)
    return result
