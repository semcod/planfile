# Ticket 379: Try bounded reconcile_index before full rebuild in ensure_ticket_index

- **ID**: ticket-379
- **Owner**: antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-14

## Goal and scope

In `planfile/core/store.py`, attempt bounded incremental `reconcile_index(self, index)` inside `ensure_ticket_index(force=False)` before falling back to a full archive `_rebuild_ticket_index_unlocked()`, and persist the captured `locator_snapshot` when a full rebuild completes cleanly (`signature_before == signature_after`). Add a regression test in `tests/test_index_repair.py`.

## Acceptance criteria

- [x] AC-01: `ensure_ticket_index(force=False)` reconciles small sprint changes incrementally without scanning unchanged cold sprints or holding `.rebuild.lock` for a full archive rebuild, while `force=True` still rebuilds cleanly.
- [x] AC-02: `pytest tests/test_index_repair.py tests/test_sqlite_ticket_index.py -q` and `./project/governance-check.sh --base origin/main` pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
