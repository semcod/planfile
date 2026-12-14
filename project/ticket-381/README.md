# Ticket 381: Scope sharded reconcile_index to changed shard files and stream sharded migration

- **ID**: ticket-381
- **Owner**: antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-14

## Goal and scope

1. Scope `planfile/core/index_repair.py` (`reconcile_index()` and `_prepare_current_sprint()`) for `sharded-yaml` stores so incremental index reconciliation reads ONLY changed `tickets-*.yaml` shard files and selects only SQLite ticket IDs mapping to those changed shards, rather than scanning every shard in the modified sprint.
2. Stream `planfile/core/store.py` (`Store.migrate_to_sharded_yaml()`) one sprint file at a time instead of loading every sprint snapshot into memory before writing shards.

## Acceptance criteria

- [x] AC-01: `reconcile_index()` in `sharded-yaml` skips untouched shards and untouched archives (`test_sharded_reconcile_index_reads_only_changed_shards`), and `migrate_to_sharded_yaml()` streams sprint files cleanly (`test_migration_streams_sprints_and_cleans_up_on_verification_error`).
- [x] AC-02: `.venv/bin/pytest tests/test_index_repair.py tests/test_sqlite_ticket_index.py tests/test_sharded_yaml_storage.py -q`, `./project/governance-check.sh --base origin/main`, and `wellman check --standard wellmanifest/new-project` all pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
