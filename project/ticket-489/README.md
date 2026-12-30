# Ticket 489: Keep the admission gate for a ticket that lost its intake document

- **ID**: ticket-489
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-30

## Goal and scope

After a return to 0.1.132, any change of `inputs` removes the intake document from the
ticket file. After the next upgrade the ticket was no longer recognized as autonomous and
started without consent (#710). A stored admission record now also marks the ticket.

The third criterion of #710, the document that `GET` does not show, is not part of this ticket.

## Acceptance criteria

- [x] AC-01: Claim and start refuse a ticket that has an admission record but no document.
- [x] AC-02: The same holds for tickets marked by a label or an executor.
- [x] AC-03: A corrected document admits the ticket again.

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
