# Ticket 547: Make two time-limited tests independent of host load

- **ID**: ticket-547
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Issue #718 names three tests that fail on a busy host and pass alone. Ticket-516 already fixed
the one for the slow provider. This ticket fixes the other two: the health check of the local
project and the store lock contention tests.

## Acceptance criteria

- [x] AC-01: The health and store lock tests pass ten times in a row under artificial load.
- [x] AC-02: The lock test still fails when a request waits for the default lock timeout.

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
