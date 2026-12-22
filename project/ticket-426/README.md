# Ticket 426: Query sprint=all view=full and widen timeout in HTTP cross-store projection adapter

- **ID**: ticket-426
- **Owner**: antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-22
- **Related Planfile**: `semcod/planfile:PLF-29322`, `semcod/planfile:PLF-29433`

## Goal and scope

Pass `sprint=all&view=full` in `_HttpTargetAdapter.find_by_dedupe_label` so archived `done`/`blocked` projected tickets in `history-YYYY-MM-DD` remain visible to readback and idempotent re-sync (instead of falling back to `sprint=current` under `legacy_unbounded_request`), and widen `_default_http_request` timeout to `60s` with read-only `GET` retries on `503`/`TimeoutError`.

## Acceptance criteria

- [x] AC-01: `_HttpTargetAdapter.find_by_dedupe_label` queries `sprint=all&view=full&label=...`.
- [x] AC-02: `_default_http_request` uses `timeout=60` and retries read-only `GET` requests only on `503`/transport timeout.
- [x] AC-03: Unit tests in `tests/test_cross_store_projection.py` enforce archived sprint visibility across two sync passes + `inspect_cross_store_queue`.
