# Ticket 422: Qualified cross-store dependencies

- **ID**: ticket-422
- **Owner**: antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-21
- **Related Planfile**: `semcod/planfile:PLF-29322`, `semcod/planfile:PLF-29433`

## Goal and scope

Add typed qualified cross-store dependency references (`external_blocked_by`),
fail-closed queue readiness enforcement, and a read-only cross-store graph
evaluator (`planfile.cross-store-readiness/v1`) across Planfile models, store
summaries, `executable_queue`, `Planfile.runnability_skip_reason`, and FastAPI
ticket endpoints while keeping native `blocked_by` strictly same-store.

## Acceptance criteria

- [x] AC-01: Qualified reference parser accepts `<owner>/<repo>:<TICKET_ID>` and `workspace:<ABS_PATH>:<TICKET_ID>`, canonicalizes repo slugs, and rejects bare unqualified IDs and path traversals.
- [x] AC-02: `evaluate_executable_candidate` and `Planfile.runnability_skip_reason` fail closed on missing/unobservable cross-store targets or unsatisfied dependencies, and resume automatically when satisfied (including archived `history-*` sprints).
- [x] AC-03: `evaluate_cross_store_graph` detects cross-store cycles, isolates colliding bare IDs across stores, preserves local `blocked_by`, and never invokes executors or mutates target stores.
- [x] AC-04: REST API `TicketCreate`/`TicketUpdate` accept and validate `external_blocked_by` (HTTP 422 on bare IDs) without sending external IDs into local `_validate_api_dag_relations`.
