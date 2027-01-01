---
type: architecture
---
# Sorting

## Summary

- `budget sort` turns unknown transactions into rules, a shop at a time. Each
  answer is a `[[rule]]` block appended to `rules.toml`, published at once
  through a Gold build. Sorting writes no decision and never edits Gold.
- Unknowns are grouped by shop name. A group can be answered on its own, or
  many at once from a ticked list.
- Nothing is written before Save. The impact is measured by Gold's own
  classifier first, and a change to an already-sorted transaction needs a
  `y` as well.
- Every answer saved in a session can be taken back in that session.
- The dashboard's sort page saves ticked suggestions the same way
  ([ADR-022](../decisions/ADR-022-dashboard-saves-sort-answers.md)).

## Groups and Suggestions

A group holds the unknowns whose descriptions share a shop name: the words
left once payment words such as "Dankort-nota", "Visa" and "MobilePay", and
words with a digit, are dropped. Groups come with the most money out first.

A suggestion comes from the household's own answers: the category that
sorted transactions with the same shop words have, or else with the same bank
labels. Its agreement is the share of those transactions that agree. A
suggestion is never applied until accepted.

## The Group Question

| Key | Does |
| --- | --- |
| Enter | Drafts the suggestion |
| a category ID or number, `?`, `/text` | Drafts that category; `?` lists them numbered, `/text` searches |
| `t` / `n` | Drafts a transfer claim, or a new category (in a new group if none fits) with its rule |
| `s` / `b` / `q` | Skips the group, steps back to the last skipped one, quits |
| `u` | Takes back the session's last saved answer |
| `i` / `m` | Lists every transaction, 20 at a time, or totals by month |
| `l` / `p` | Opens the suggestion list, or the transfer pairs |
| `h` | Lists these keys |

When a saved rule leaves part of its group unknown, that remainder is asked
next.

## The Draft

A draft's rule matches the group's shop name with `description_contains`,
at priority 0, under the ID `r-sort-<shop>`. Its menu changes one field at a
time: the text (contains, starts with, exactly, or a regex), the account,
money in or out, and the priority. The priority menu lists the existing rules
the draft's transactions match, so it can go above, the same as, or below
one. Each field is marked `[default]`, `[chosen]` or `[changed; was …]`.

The draft shows how many of the group it sorts and why any stay unknown.
A sorted transaction is one the current inputs sort without the draft.
Each it would move is a card with its date, account,
amount, description, and the category now and after; `[8] Every change`
lists them with their rule IDs. A draft that sorts none of its group, or
would leave a sorted transaction unknown, cannot be saved: its menu offers
only the edits that could put it right. A transfer claim is the exception to
the first: it waits for its other leg.

`Not sure` saves the rule marked `unsure = true`. It sorts the same, and
`budget sort --unsure` lists such rules to confirm or change.

## Lists

The suggestion list and the transfer pairs are answered as a batch. Every
line starts ticked, a number unticks it, and `a` shows what they do
together; Save then publishes them once. A transfer pair is an unknown money out and an unknown
money in on the same day, with the same amount, in another account. Each side's
group gets a transfer claim. An unticked line is asked later in the loop.

## Saving

A save runs under the writer lock and measures the impact again. If it
changed since it was shown, nothing is written and the new impact is shown.
The files are then written and Gold rebuilt. If anything stops the build,
Ctrl+C included, every file the save wrote gets its old text back. In
production a backup set follows each save.

## Taking an Answer Back

In the session, `u` restores the exact bytes each file had before the save,
and publishes again. It refuses, with nothing written, when a file changed
since the save.

After the session, delete the rule's block from `rules.toml`, and any
category the answer added from `taxonomy.toml`, then `budget rebuild`.
`budget undo` alone is not enough: it moves the pointer back, but the rule
stays in `rules.toml`, so the next build applies it again.

## Colour

A screen gets colour, and a pipe, a file or `TERM=dumb` plain text. A
non-empty `FORCE_COLOR` turns it on anywhere, and a non-empty `NO_COLOR`
turns it off whatever else is set.
