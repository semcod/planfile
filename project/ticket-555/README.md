# Ticket 555: Keep the ticket index current when a finished ticket is archived

- **ID**: ticket-555
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Issue #403: a finished ticket is moved to the history at once. The store then skipped the index update,
so every completion left the index stale and the queue answered 503 until the background repair.

## Acceptance criteria

- [x] AC-01: After a ticket is completed, failed or canceled, or tickets are archived, the index is current and equal to a full rebuild, for both storage formats.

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
