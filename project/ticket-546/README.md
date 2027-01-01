# Ticket 546: Confirm a relative due event from a merged GitHub pull request

- **ID**: ticket-546
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Ticket-544 lets a ticket wait for an event, but its time had to be typed by hand. This ticket
adds one explicit command that reads the merge time of the awaited pull request from GitHub.

There is no background polling, and the due time stays informative.

## Acceptance criteria

- [x] AC-01: planfile ticket due confirm --from-github records the merge time that GitHub reports for the awaited pull request.
- [x] AC-02: An open, unmerged or unreadable pull request records nothing, and the ticket keeps waiting.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 64/100 |
| Complexity | M |
| Estimated effort | 57 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
