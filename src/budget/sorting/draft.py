# Copyright 2026 Therkel
"""Translate one answer to permanent rules and preview them with Gold."""

import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from budget.gold.classification import Classified, classify
from budget.inputs import ConfigurationSnapshot, load_configuration
from budget.sorting.state import State


def quote(value: str) -> str:
    """Quote a TOML basic string."""
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


@dataclass(frozen=True)
class Draft:
    """An unsaved answer."""

    text: str
    category: str
    taxonomy: str = ""
    mode: str = "normalized"
    account: str = "any"
    direction: str = "any"
    selected: frozenset[str] = frozenset()
    batch: tuple[str, ...] = ()
    priority: int = 0
    previous: dict[str, str] = field(default_factory=dict)

    def conditions(self) -> str:
        """Compile editable text and optional scope to rule conditions."""
        kind = self.mode.replace("-", "_")
        pattern = self.text
        if kind == "exact" or not pattern.strip():
            kind = "regex"
            pattern = r"\A" + re.escape(pattern) + r"\Z"
        lines = [f"description_{kind} = {quote(pattern)}"]
        if self.account != "any":
            lines.append(f"account = {quote(self.account)}")
        if self.direction != "any":
            lines.append(f"amount_sign = {quote(self.direction)}")
        return "\n".join(lines)

    def block(self, used: set[str]) -> str:
        """Assign a free rule ID and render its TOML."""
        index = 1
        while f"sort-{index}" in used:
            index += 1
        used.add(f"sort-{index}")
        outcome = (
            f"category = {quote(self.category)}"
            if self.category
            else "transfer_claim = true"
        )
        return f"""
[[rule]]
id = "sort-{index}"
priority = {self.priority}
[rule.when]
{self.conditions()}
[rule.then]
{outcome}
"""


@dataclass
class Preview:
    """Validate precisely the bytes the operator would save."""

    files: dict[str, bytes]
    config: ConfigurationSnapshot
    after: Classified


def preview(state: State, draft: Draft) -> Preview:
    """Include the effects of manual decisions and transfer pairing."""
    files = state.files.copy()
    used = set(state.inputs.configuration.rules)
    for text in draft.batch or (draft.text,):
        files["rules.toml"] += replace(draft, text=text).block(used).encode()
    files["taxonomy.toml"] += draft.taxonomy.encode()
    with TemporaryDirectory(dir=state.profile.root) as folder:
        profile = replace(state.profile, inputs=Path(folder))
        for name, data in files.items():
            profile.input_file(name).write_bytes(data)
        config = load_configuration(profile)
    after = classify(
        tuple(state.gold.values()), state.rows, config, state.inputs.log.gold
    )
    return Preview(files, config, after)
