# Ticket 545: Keep a stable creation time for tickets without created_at

- **ID**: ticket-545
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

A stored ticket without created_at gets the current time at every read, so lists sorted by date change each time. In maskservice/c2004 113 imported tickets are affected.

## Acceptance criteria

- [x] AC-01: A ticket without created_at reports the oldest time in its record: updated_at, source or history.
- [x] AC-02: A stored created_at is never replaced, and a new ticket without any time uses the current time.
- [x] AC-03: Reading does not change the store.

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
