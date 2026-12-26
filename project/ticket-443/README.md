# Ticket 443: Keep sharded reconcile_index scoped when metadata.yaml is rewritten

- **ID**: ticket-443
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-26

## Goal and scope

In live production (`subactor-planfile-central-595-20261214`), `ticket_index_reconcile_fallback reason=budget_tickets consumed_bytes=35331195 ids=2279` fired repeatedly because `metadata.yaml` in `current.shards` (59 B) and `history-2026-12-26.shards` (79 B) had updated `mtime_ns` alongside only 4 changed shard files. `index_repair._changed_ticket_shards_for_sprint()` skipped `manifest.json` but not `metadata.yaml`, invalidating shard-scoped reconciliation for all 1,795 tickets in `current` plus the history sprint (`2,279 > MAX_REPAIR_TICKETS=2048`) and forcing full 41,383-ticket / 1.2 GB SQLite rebuilds.

Fix:
1. `planfile/core/index_repair.py`: skip `metadata.yaml` in `_changed_ticket_shards_for_sprint()` only when `(sprint, path_str)` exists in both `before_sources` and `after_sources` (new/removed sprints still fall back to full sprint reconciliation).
2. `tests/test_index_repair.py`: add 2 regression tests covering shard scoping with touched `metadata.yaml` and fallback on new/removed `metadata.yaml`.

Note: avoiding unnecessary `metadata.yaml` rewrites in `ShardedYamlStorage.write_sprint()` is intentionally left out to stay within this ticket's 2-file budget.

## Acceptance criteria

- [x] AC-01: In-place `metadata.yaml` rewrites keep `reconcile_index` scoped to changed `tickets-*.yaml` shards without triggering a full rebuild, while added/removed `metadata.yaml` falls back safely.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
