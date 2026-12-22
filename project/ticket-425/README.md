# Ticket 425: Add idempotent cross-store ticket projection and queue diagnostics

- **ID**: ticket-425
- **Owner**: antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-22
- **Related Planfile**: `semcod/planfile:PLF-29322`, `semcod/planfile:PLF-29433`

## Goal and scope

Implement `planfile.cross_store_projection` (`sync_cross_store_projections`, `inspect_cross_store_queue`, `build_projection_dedupe_key`) and expose `planfile cross-store-project` / `planfile ticket cross-store-project` supporting repository-identity-bound deduplication, readback mismatch diagnostics, stage gating across stores, and strict HTTP API OpenAPI compatibility without invoking executors.

## Acceptance criteria

- [x] AC-01: Projected tickets bind `(repository, store_identity, source_ticket_id)` cleanly without colliding on shared IDs like `PLF-002` or `PLF-004`.
- [x] AC-02: `inspect_cross_store_queue` reports missing qualifications/dependencies read-only and returns `ok: true` with 0 duplicates after idempotent sync.
- [x] AC-03: Downstream rollout, adapter retirement, model comparison, and CoreS3 stages remain `held`/`blocked` until predecessors complete, and unlock accurately when predecessors transition to `done`.
- [x] AC-04: Offline unit/CLI tests in `tests/test_cross_store_projection.py` pass alongside `tests/test_cross_store_dependencies.py` and `tests/test_executable_queue.py`.
