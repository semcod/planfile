# Ticket 554: Create a ticket with --no-sync without reading GitHub

- **ID**: ticket-554
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Issue #845: `planfile ticket create --no-sync` still read all issues from GitHub before it wrote the ticket.

## Acceptance criteria

- [x] AC-01: With --no-sync, ticket create does not import issues; an explicit --inbound-sync still does, and the default does not change.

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
