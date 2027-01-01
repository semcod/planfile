# Ticket 549: Show a ticket without waiting for an index rebuild

- **ID**: ticket-549
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Issue #540: `planfile ticket show` tried to repair the index and waited up to ten seconds for
another process. The error it ended with is already fixed on `main`; the wait is not.

## Acceptance criteria

- [x] AC-01: planfile ticket show returns current data without rebuilding the index or waiting for its lock.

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
