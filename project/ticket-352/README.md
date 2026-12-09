# Ticket 352: Start reconcile_index budget after acquiring mutation lock

- **ID**: ticket-352
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-09

## Goal and scope

Move the `MAX_REPAIR_SECONDS` deadline start in `planfile/core/index_repair.py:reconcile_index` inside `with store.mutation_lock():` (and handle `MAX_REPAIR_SECONDS <= 0` explicitly via `_budget_exceeded`), so waiting on `.store.lock` or pre-parsing the `current` sprint outside the lock does not exhaust the incremental repair budget and trigger full 1 GB SQLite archive rebuilds under concurrent write traffic.

## Acceptance criteria

- [x] AC-01: `reconcile_index()` starts its `MAX_REPAIR_SECONDS` timer after acquiring `store.mutation_lock()`.
- [x] AC-02: Non-positive `MAX_REPAIR_SECONDS` still fails budget checks deterministically without relying on lock waits or coarse clock deltas.
- [x] AC-03: Regression tests verify lock waits and pre-lock prepare delays do not abort incremental reconciliation or trigger `_rebuild_ticket_index_unlocked`, while slow in-lock work still respects `MAX_REPAIR_SECONDS`.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 52/100 |
| Complexity | M |
| Estimated effort | 51 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
