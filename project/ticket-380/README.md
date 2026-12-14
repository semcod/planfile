# Ticket 380: Harden incremental index repair against SQLite contention and budget fallbacks

- **ID**: ticket-380
- **Owner**: antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-14

## Goal and scope

In `planfile/core/sqlite_index.py`, `planfile/core/index_repair.py`, and `planfile/core/store.py`, prevent transient SQLite read contention and tight repair time budgets from causing `reconcile_index()` / `ensure_ticket_index()` to silently fall back to full 35k-ticket rebuilds on busy servers, emit structured `ticket_index_reconcile_fallback` warnings on fallback paths, and persist `source_locator_snapshot_v1` on automatic (`force=False`) clean `Store._rebuild_ticket_index_unlocked()` runs.

## Acceptance criteria

- [x] AC-01: Repair-path SQLite read contention (`_is_sqlite_contention`) in `reconcile_index()` helpers propagates as `TicketIndexContentionError("ticket_index_repair_busy")` out of `reconcile_index()` and `ensure_ticket_index()`, repair reads use a bounded `2.0s` timeout, fallback paths log structured `reason=`, `MAX_REPAIR_SECONDS` is `20.0`, and automatic (`force=False`) clean store rebuilds persist `source_locator_snapshot_v1`.
- [x] AC-02: `tests/test_index_repair.py`, `tests/test_sqlite_ticket_index.py`, `./project/governance-check.sh --base origin/main`, and `wellman check` pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
