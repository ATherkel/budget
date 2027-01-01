# Copyright 2026 Therkel
"""The draft's priority: ranked against a rule it overlaps, or typed exactly."""

from collections.abc import Collection, Sequence
from dataclasses import fields
from datetime import date

from budget.inputs.rules import Rule, RuleConditions
from budget.sorting.menus import choose, paged
from budget.sorting.reports import INDENT, say
from budget.suggesting import toml_string


def ask_priority(
    current: int,
    overlapping: Sequence[tuple[Rule, frozenset[str]]],
    members: Collection[str],
) -> int | None:
    """Ask the draft's priority; `None` when Back is chosen.

    `overlapping` holds each other rule matching what the draft matches, with
    those it matches; `members` are the group's own transactions. With no
    such rule only an exact priority is asked.
    """
    say("")
    say(f"Current priority: {current}")
    if not overlapping:
        return _exact_priority(current)
    labels = [_rule_card(rule, shared, members) for rule, shared in overlapping]
    chosen = paged(
        "RELEVANT RULES", labels, "Reference rule: ", size=4, mode="priority"
    )
    if chosen is None:
        return None
    if chosen == len(labels):
        return _exact_priority(current)
    reference = overlapping[chosen][0]
    return _relative_priority(reference.rule_id, reference.priority, current)


def _rule_card(rule: Rule, shared: frozenset[str], members: Collection[str]) -> str:
    """Say a rule the draft overlaps: its ID, priority, conditions and overlap."""
    selected = len(shared & set(members))
    overlap = f"{_rows(len(shared))} overall; {_rows(selected)} selected"
    return "\n".join(
        (
            f"{rule.rule_id} · priority {rule.priority}",
            f"{INDENT}Conditions: {conditions(rule.when)}",
            f"{INDENT}Overlap: {overlap}",
        )
    )


def _rows(count: int) -> str:
    """Count matching rows, as the overlap says them."""
    return f"{count} matching row{'' if count == 1 else 's'}"


def _relative_priority(rule_id: str, priority: int, current: int) -> int | None:
    """Offer below, the same as, or just above a rule's priority, or an exact one."""
    below, above = priority - 10, priority + 1
    say("")
    say(f"Priority relative to {rule_id} (currently {priority})")
    choices = (below, priority, above)
    labels = [
        f"{name}: {value}{' [current]' if value == current else ''}"
        for name, value in zip(("Below", "Same", "Above"), choices, strict=True)
    ]
    index = choose([*labels, "Enter exact integer"], "Priority: ")
    if index is None:
        return None
    return choices[index] if index < len(choices) else _exact_priority(current)


def _exact_priority(current: int) -> int | None:
    """Ask an integer until one is typed; Enter keeps the current, `b` goes back."""
    while True:
        typed = input(f"Exact priority [current {current}]: ").strip()
        if typed.lower() == "b":
            return None
        if not typed:
            return current
        try:
            return int(typed)
        except ValueError:
            say("Priority must be an integer, or b for Back.")


def conditions(when: RuleConditions) -> str:
    """Say the conditions a rule sets as `rules.toml` writes them, `; ` apart.

    A list of patterns, any of which holds, is written as a TOML list.
    """
    said = []
    for field in fields(when):
        value = getattr(when, field.name)
        if value in (None, ()):
            continue
        if isinstance(value, tuple) and len(value) > 1:
            shown = "[" + ", ".join(map(_toml_value, value)) + "]"
        else:
            shown = _toml_value(value[0] if isinstance(value, tuple) else value)
        said.append(f"when.{field.name} = {shown}")
    return "; ".join(said)


def _toml_value(value: object) -> str:
    """Write one condition's value as `rules.toml` takes it.

    A date is a TOML date; text and amounts are quoted, as amounts must be.
    """
    return str(value) if isinstance(value, date) else toml_string(str(value))
