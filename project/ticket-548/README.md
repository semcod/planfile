# Ticket 548: Verify the target store and repository before appending evidence

- **ID**: ticket-548
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Issue #541: two receipts were written to an unrelated ticket in another store, because only the
ticket ID was compared. A writer can now state which ticket it observed, and the append refuses
any other ticket.

## Acceptance criteria

- [x] AC-01: Evidence with an expected target is refused before any write when the store, the ticket name or the repository differs.
- [x] AC-02: Callers without an expected target keep the present behaviour.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 60/100 |
| Complexity | L |
| Estimated effort | 64 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
