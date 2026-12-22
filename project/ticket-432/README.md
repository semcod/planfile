# Ticket 432: Use read-only WAL snapshots and handle SQLite contention on ticket read paths (#635)

- **ID**: ticket-432
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-22

## Goal and scope

Move the remaining `SQLiteTicketIndex` read paths onto `?mode=ro` WAL snapshot
connections (`_meta_read_connection`, `_read_connection`), translate SQLite
contention in `Store._run_indexed_read` into `TicketIndexContentionError`, and
catch `StoreLockTimeoutError` alongside `TicketIndexContentionError` in
`_ticket_list_response` and `discover_tickets` so contention degrades to YAML
or retryable `503` instead of `500` (relates to issue `#635`).

## Acceptance criteria

- [x] AC-01: All `SQLiteTicketIndex` ticket read/status paths use read-only WAL snapshots when initialized and do not block on writer locks or run DDL upgrades.
- [x] AC-02: SQLite contention and `StoreLockTimeoutError` on indexed read/list/discovery paths degrade cleanly without HTTP `500`, verified by ruff, pytest, governance, and `wellman check`.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 60/100 |
| Complexity | L |
| Estimated effort | 67 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
