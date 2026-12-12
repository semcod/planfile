# Ticket 361: Track agent execution provenance and follow-up tickets

- **ID**: ticket-361
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-12

## Goal and scope

Add a typed execution audit to Planfile so operators can correlate a task,
agent session, harness, effective model, decisions and resulting tickets.
Project committed observations to the configured UriBus without changing the
ticket dependency graph or treating telemetry as authorization.

SESSION_EXECUTION_AUTHORIZATION: the owner requested execution provenance,
follow-up ticket lineage and UriBus plans, events and logs in the active session.

## Acceptance criteria

- [x] AC-01: Preserve task hardness independently of model reasoning effort.
- [x] AC-02: Keep per-run plan, model, outcome, log and ticket links after retries and completion.
- [x] AC-03: Retry UriBus projection with the same identity and surface its receipt or pending state.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 68/100 |
| Complexity | L |
| Estimated effort | 76 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
