# Ticket 551: Repair index projections after an older writer

- **ID**: ticket-551
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Issue #401: an older Planfile version updates the ticket rows of the shared index but not the newer
derived tables. The index then counts as current while the operational list is empty or outdated.

## Acceptance criteria

- [x] AC-01: After a write or a rebuild by an older version, the operational list, the labels and the routes match the tickets.
- [x] AC-02: A current index is still read without a writable connection.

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
