# Ticket 435: Let an interrupted fleet sync continue where it stopped

- **ID**: ticket-435
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-22

## Goal and scope

An inbound sync that reached its deadline did not move the cursor, so the next
run began again with the first ticket (issue 649). A repository that needs more
than 45 seconds never caught up. Now each run continues where the last stopped.

SESSION_EXECUTION_AUTHORIZATION: the user approved the fix of issue 649
(2026-12-22).

## Acceptance criteria

- [x] AC-01: A second run handles only the remaining tickets and loses no update.
- [x] AC-02: The cursor never passes a ticket that waits for reconciliation.

A quarantined ticket is recorded and passed, as in a completed run. Stopping at
it would block the repository for good.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 60/100 |
| Complexity | M |
| Estimated effort | 51 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
