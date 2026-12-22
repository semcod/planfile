# Ticket 427: Avoid index rebuild lock contention in next_ticket and get_ticket read paths

- **ID**: ticket-427
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-22

## Goal and scope

Addresses `semcod/planfile#635`: avoid `ticket_index_rebuild_lock` contention on read-only `next_ticket` / `_ticket_snapshot_with_dependencies` / `runnability_skip_reason` calls and fall back cleanly to durable YAML lookup when `Store.get_ticket` encounters `StoreLockTimeoutError`.

## Acceptance criteria

- [x] AC-01: `Planfile` read paths call `store.get_ticket(..., repair_index=False)` via `_get_ticket_read_only` while preserving monkeypatched `pf.get_ticket` hooks in tests.
- [x] AC-02: `Store.get_ticket` catches `StoreLockTimeoutError` alongside `TicketIndexContentionError` and falls back to `_locate_ticket_source`.
- [x] AC-03: Unit tests verify `next_ticket`, `runnable_report`, `get_ticket`, and `GET /tickets/next` return `HTTP 200` without calling `ensure_ticket_index` or failing under rebuild lock contention.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 56/100 |
| Complexity | M |
| Estimated effort | 57 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
