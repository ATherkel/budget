---
type: decisions
---
# ADR-022: Let the Dashboard Save Sort Answers

**Status:** Accepted. Amends [Dashboard Access](../architecture/operations.md#dashboard-access),
where login and logout were the only writing routes.

## Context

The household sorts its unknown transactions mostly from a phone, in short
gaps, and mostly by approving what past answers suggest. The phone already
reaches `budget serve` over the tailnet
([Away from home](../architecture/operations.md#away-from-home)), but the
dashboard only reads. `budget sort` asks at a terminal on the PC, which is on
only some days and is rarely where the household is.

Two other ways were weighed. An SSH session runs `budget sort` from the
phone, but a terminal on a phone is slow to answer at, and it needs a second
service on the PC. A suggestions file in OneDrive, ticked on the phone and
read by the next `budget sort`, adds a file format to keep and leaves the
answers unpublished until the PC runs.

## Decision

The dashboard gets one writing route besides login and logout: saving sort
answers.

- **One save for the ticked list.** The page lists the suggested categories
  ticked. Unticked rows are left for later, and nothing is applied until it
  is saved. Saving writes every ticked answer's rule, then publishes once and,
  in production, backs up once.
- **The same operation as `budget sort`.** The route calls the application
  operation the terminal calls. It runs under the writer lock with the same
  checks: committed code, built stores, and a backup allowed in production.
  It writes only `rules.toml` among the inputs. The dashboard's pages still
  read Gold only ([ADR-004](ADR-004-analytics-only-reads-gold.md)).
- **What was shown is what is saved.** The form carries the publication it
  was built from. When the current publication has moved on, or a ticked
  answer would now do something else, nothing is written, and the page shows
  the refreshed list.
- **A busy lock refuses.** When another command holds the writer lock, the
  save writes nothing and says to try again.
- **Guarded like every page.** The route needs the login cookie, which is
  `SameSite=Strict`, so another site's form can't post to it. Its answer is a
  redirect to the page, which shows the share of money out sorted and is
  never cached.
- **No undo on the page.** A saved answer stays in `rules.toml`, so
  `budget undo` alone does not take it back: see
  [Taking an Answer Back](../architecture/sorting.md#taking-an-answer-back).

## Consequences

- `budget serve` now needs write access to the inputs folder, the stores
  and, in production, the backups folder.
- A save from the phone works only while the PC runs `budget serve`.
- A form that could be replayed is the new risk. The form carries its
  publication, and the save measures again under the lock, so a replayed
  form writes nothing.
