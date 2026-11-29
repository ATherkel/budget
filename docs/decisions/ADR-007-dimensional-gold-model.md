---
type: decisions
---
# ADR-007: Model Gold Dimensionally, with Balance Snapshots and Coverage Published by Gold

**Status:** Accepted. Supersedes ADR-006 for coverage placement and the Gold interface.

## Context

Reports need trustworthy account balances, per-account, per-month coverage
([ADR-006](ADR-006-balance-chain-reconciliation.md)) and category rollups. A
flat list of transactions serves none of them well. Balances are
semi-additive, so they can't be summed out of a transaction list. Evaluating
the balance chain needs a deterministic order of transactions within a date,
which only the upstream layers know.

## Decision

Gold is a small dimensional model with three facts:

- **Booked transaction**: one row per booked transaction on one account.
- **Category allocation**: one row per category allocation of a booked
  transaction ([ADR-008](ADR-008-category-allocation-grain.md)).
- **Monthly balance snapshot**: one row per account per reporting month of its
  managed period, including months with no transactions.

The facts share conformed **Account** and **Date** dimensions; allocations
also reference **Category**, a fixed two-level hierarchy (group → category).
Every dimension is Type 1 and keyed by a durable, household-assigned
identifier, with no surrogate keys.

Type 1 restates history, and two things keep that from losing it. A key is
immutable and never reused, and every category rename, regrouping,
retirement and direction change is recorded in
[`category-changes.md`](../domains/category-changes.md). Reading a report
exactly as it was is met by retaining its publication
([`publications.md`](../architecture/publications.md)). Type 2 would not meet
it: it keeps what a category was called, not how a transaction was
classified.

Gold, not analytics, evaluates the balance chain. It publishes a balance
check on every transaction and coverage on every monthly snapshot, and
analytics never recomputes them.

Consumers read one storage-neutral `GoldRepository` of typed records. Source
lineage sits behind a separate `GoldLineageRepository` for review and audit
tooling, so source identifiers, such as the parent Silver transaction, never
reach report code. A transaction's classification (its source, rule ids and
decision id) is household configuration, not a source identifier, so the
consumer contract carries it. Transfer evidence and bank labels stay in
lineage. [`gold-contract.md`](../architecture/gold-contract.md) owns the
fields.

## Considered Options

- **A flat transaction list only.** Rejected. Every consumer would re-derive
  balances, coverage and hierarchy, source identifiers would leak into report
  code, and it can't represent a known `no_data` month.
- **Wide rows with dimension attributes copied onto each transaction.**
  Rejected. It hides the dimensional model, copies hierarchy attributes onto
  every row, and still carries no balances.
- **Coverage computed in analytics.** Rejected. It needs source-derived order
  and managed-period knowledge analytics should not hold, and every future
  consumer would repeat it.
- **Daily balance snapshots.** Deferred. Monthly snapshots match the
  reporting period, and each transaction's bank-stated balance answers
  intra-month questions.

## Consequences

- ADR-006's whole-period evidence rules hold in Gold: a verified quiet month
  is complete, and every month a broken link crosses is partial.
- Silver must supply a stable canonical identity and a deterministic
  per-account order for booked transactions, including within a date
  ([ADR-009](ADR-009-transaction-identity.md)).
- Type 2 dimensions, a counterparty dimension or daily snapshots would each be
  a contract version change. Type 2 would put a versioned key on the facts,
  reversing the durable-key decision. Several allocations per transaction would
  not: that grain is published already.
