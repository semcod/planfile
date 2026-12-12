# Ticket 368: Normalize execution-state aliases to the canonical Planfile vocabulary

- **ID**: ticket-368
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-12

## Goal and scope

Execution state was a free string. Producers wrote `in_progress`, `active`, `assigned`, `queued`, `completed`, `succeeded`, `cancelled`, `error` and hyphenated forms, while the store and consumers used `running`, `claimed`, `ready`, `done`, `canceled`, `failed`. Every consumer had to re-implement the mapping, and a spelling change could look like a new state.

Normalize known aliases when a `TicketExecution` is read or written and store one canonical Planfile execution vocabulary. Unknown values are preserved unchanged for evidence.

`SESSION_EXECUTION_AUTHORIZATION` — the owner asked to make current projects resilient to naming and schema changes and to continue the repair.

## Acceptance criteria

- [x] AC-01: `TicketExecution.state` canonicalizes known aliases (`in_progress`/`active`→`running`, `assigned`→`claimed`, `queued`→`ready`, `completed`/`succeeded`→`done`, `cancelled`→`canceled`, `error`→`failed`, hyphenated waiting forms, empty→`pending`).
- [x] AC-02: Unknown states are preserved unchanged; canonical states remain unchanged.
- [x] AC-03: Provenance, ticket execution, reconcile, executable queue, claim, precondition and legacy-dependency tests pass (`98 passed`).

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
