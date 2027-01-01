---
type: architecture
---
# Sorting Unknowns

## Summary

`budget sort` asks about unknown transactions in the current publication.
It starts with possible transfers, then takes the group moving the most
money in either direction. A bank label can suggest a category. Enter
accepts the suggestion into a draft.

- Use `i` to inspect the group, `?` for numbered categories and `m` for monthly
  totals. Choose a category by ID or number, create one with `n`, or claim
  a transfer with `t`.
- Edit the text match, account, direction, outcome or priority. Check the
  preview and choose Save to append a permanent rule. Future transactions
  can match it too. If the rule covers only part of the group, the rest
  comes next.
- Use `s` to skip, `b` to go back without writing and `q` to quit. At the
  group question, `b` reopens the most recent skip. Each `u` restores the
  files from before the latest save in this session, republishes Gold and reopens that
  group. Undo stops if another edit changed a file it would restore.
- Terminal colours distinguish headings, suggestions, money and keys.
  Output stays plain on pipes, files and dumb terminals unless
  `FORCE_COLOR` is set. A nonempty `NO_COLOR` takes precedence.

See [rule conditions](classification.md#what-a-rule-may-test) and the
[command reference](operations.md#commands).

## Modules

`conversation` tracks skipped groups and saves for the session. Both
`draft` and `pairs` use `writing` to prepare proposed files, `impact` to
compare classifications, `cards` to show the preview and `saving` to
publish the confirmed answer.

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

For a possible transfer, the same amount leaves one account and enters
another on the same day. The descriptions can differ. Use `p` to select
pairs. Pairs sharing a description group toggle together because one rule
covers that whole group. One Save publishes the selected rules together.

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
