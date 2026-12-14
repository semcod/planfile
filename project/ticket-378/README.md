# Ticket 378: Raise incremental ticket index repair budget for multi-sprint archive bursts

- **ID**: ticket-378
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-14

## Goal and scope

Raise `MAX_REPAIR_BYTES` from `32 MiB` to `64 MiB` and `MAX_STORED_CHANGED_SPRINTS` from `4` to `8` in `planfile/core/index_repair.py` so multi-sprint archive bursts (e.g. `current` plus several daily `history-YYYY-MM-DD` shards and `history-locations.yaml`) reconcile incrementally instead of falling back to repeated full-archive rebuilds and 503 contention.

## Acceptance criteria

- [x] AC-01: `MAX_REPAIR_BYTES = 64 * 1024 * 1024` and `MAX_STORED_CHANGED_SPRINTS = 8` in `planfile/core/index_repair.py`.
- [x] AC-02: `tests/test_index_repair.py` covers 5-sprint incremental stored-baseline reconciliation and fallback above `MAX_STORED_CHANGED_SPRINTS`.
- [x] AC-03: `pytest tests/test_index_repair.py`, `./project/governance-check.sh --base origin/main`, and `wellman check` pass with 0 errors.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
