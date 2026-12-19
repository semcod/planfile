# Ticket 408: Run the hosted planfile tests on all runner cores

- **ID**: ticket-408
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-19

## Goal and scope

Pull requests wait for the required hosted jobs `ci-loop` and `test`. In PR 615
their tests took 346 s, 243 s and 147 s in one process. Use every runner core.

## Acceptance criteria

- [x] AC-01: The whole suite passes in parallel workers.
- [x] AC-02: No test, job name or required check changes.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 48/100 |
| Complexity | M |
| Estimated effort | 47 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
