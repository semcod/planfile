# Ticket 438: Add bounded CAS reprioritize and discover adapters to PlanfileClient (tc-03)

- **ID**: ticket-438
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-25

## Goal and scope

Scope task `semcod/planfile/tc-03`. Readback confirmed `TicketProposalV1`,
`proposals.admit()`, `PATCH /tickets/{ticket_id}` (`expected_updated_at`),
`claim_ticket_with_receipt`, and `discover_tickets(..., limit, cursor)` already exist.
Only the bounded public SDK adapters on `PlanfileClient` were missing:
- `PlanfileClient.reprioritize(ticket_id, priority, *, expected_updated_at, reason=None, actor=None)`
  wraps existing `update_ticket(..., expected_updated_at=...)` with mandatory CAS,
  canonical priority validation via `normalize_inbound_priority`, typed
  `version_conflict` handling on `TicketUpdatedAtConflictError`, and post-write readback.
- `PlanfileClient.discover(...)` delegates directly to existing `discover_tickets(...)`
  with cursor pagination and no new queue or index.

## Acceptance criteria

- [x] AC-01: `reprioritize()` updates priority only, preserving status, scope (`files`), execution state, and assignee/executor, with readback.
- [x] AC-02: Stale `expected_updated_at` returns `code="version_conflict"` (`retryable=False`) without mutating the ticket; blank CAS and invalid priority return `invalid_transition`; missing ticket returns `ticket_not_found`.
- [x] AC-03: `discover()` paginates through existing cursor API without duplicates and rejects invalid cursors; no new queue is introduced.
- [x] AC-04: Existing `PlanfileClient` startup boundary (`test_public_api_startup.py`) and contract tests (`test_public_contracts.py`) pass.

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
