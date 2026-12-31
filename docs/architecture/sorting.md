---
type: architecture
---
# Sorting Unknowns

## Summary

- `budget sort` asks about the current publication's unknown transactions one
  group at a time, the group moving the most money first, in or out alike.
  A group holding a transfer pair (the same amount out of one account and
  into another on the same day, whatever their texts) comes before the rest,
  with a transfer suggested. While pairs wait, `p` lists them all, ticked;
  one Save writes a transfer rule for each ticked pair's texts.
- **An answer is a permanent rule**, appended to `rules.toml`. It covers the
  group and every later transaction with the same text, not only the ones
  shown.
- **Nothing is saved unseen**: each answer shows its impact, measured by
  Gold's own classifier, before it is written.
- **`b` goes back one step at every question** and writes nothing. At a
  group's question it asks the latest skipped group again.
- **`u` undoes the latest answer saved this session**: its files go back to
  what they held before it, Gold is published from them, and its group is
  asked again. Each `u` goes one answer further back. A file changed
  elsewhere since that answer refuses the undo, writing nothing, and so
  refuses every later `u` of the session. Older answers are changed by
  hand in `rules.toml`.
- **Asked without the lock, saved under it**: the impact is measured again
  under the writer lock, and an answer whose impact moved is asked again.
- **Colour on a terminal**: group and section headings bold, the suggestion
  green, money out red and in green in a group's examples, keys to type
  yellow. A dumb terminal,
  a pipe or a file gets none, unless `FORCE_COLOR` asks; `NO_COLOR` always
  turns it off.
- Rule conditions: [classification](classification.md#what-a-rule-may-test).
  The command's row: [operations](operations.md#commands).

## Modules

`budget.sorting` holds one module for each concern:

| Module | Owns |
| --- | --- |
| `grouping` | The unknown groups, and the rule conflicts and unpaired transfer claims that hold them |
| `suggestion` | The categories to answer with, and the one the bank label suggests |
| `text_match` | The text a sorted rule matches: its strategy, its `when` line and whether it is valid |
| `writing` | An answer's new `rules.toml` and `taxonomy.toml` text |
| `impact` | What that text changes, by Gold's own classifier |
| `disclosure` | What is said about the impact before saving |
| `cards` | Cards that show transactions: a draft's changes and matches, and a group's rows |
| `draft` | An answer as a draft: its criteria, its impact and its next actions |
| `menus` | The draft's menus: a numbered list ending in Back, or a long list by pages |
| `priority` | The draft's priority: ranked against a rule it overlaps, or typed exactly |
| `pairs` | Every same-day transfer pair at once: ticked, then accepted together |
| `saving` | Writing the files under the lock, checked, then published |
| `reports` | The progress line and the month table |
| `colour` | Whether to colour, and the styles: headings, suggestion, money and keys |
| `conversation` | The questions and answers at the terminal |

## What It Reads

- **Gold**, the current publication: its unknown transactions, each
  account's currency, and its classification review items.
- **Silver**: the bank's category labels, which only suggest a category, and
  the transactions the impact classifies.
- **Inputs**: `accounts.toml`, `taxonomy.toml` and `rules.toml`, and the
  decision log in force.

## Groups and Rule Scope

A group is the unknowns that share a normalised description, and its rule
tests `description_normalised`. A description whose normalised text holds
no letters, such as a reference number, a date or an amount like "250,00", is
grouped by its exact text instead. Its rule is `description_regex` with that
text escaped and anchored at both ends (`\A…\Z`), so ignoring case cannot
widen the match. The group and the impact say which of the two the rule
matches.

## Impact and Confirmation

`impact` classifies every transaction twice: with the inputs as they are, and
with the answer's new text in a temporary copy. The difference is shown as
newly sorted, sorted differently, made unknown, waiting for a transfer's
other leg and unchanged, with the money in and out per currency.

- An answer that changes an already-sorted transaction lists that change and
  saves only on `y`; `l` lists every change.
- An answer must newly sort a member, or leave a transfer claim waiting.
  One that does neither writes nothing and says, for each reason
  among the members, why they stay unknown, such as a zero amount or rules
  that disagree.
- Inputs that no longer classify as the current publication does, as after a
  hand edit, refuse every answer until `budget rebuild` publishes them, since
  the impact would compare against what is not published.

## Locking and Recovery

Each answer is asked with no lock held. Saving then takes the writer lock,
reads the inputs again and measures the impact again; if it differs from the
one shown, nothing is written. Under the lock, in order:

1. In production, uncommitted code and what `budget backup` would refuse are
   refused first.
2. The files are written and `check` must accept them; a refusal puts them
   back and asks the group again.
3. Gold is published. Any failure before this puts the files back and ends
   the session. A file that cannot be put back is named, to undo by hand
   before `budget check`. A failure or interrupt after Gold published keeps
   the files, which match the publication, and names that publication.
4. In production, a backup set is written. If it fails, the answer stays
   published and `budget backup` is the next step.

To undo an answer, delete its `r-sort-…` rule, and for an `n` answer the
category and any group it added to `taxonomy.toml` if nothing else uses them,
then run `budget rebuild`.
