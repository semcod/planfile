# Ticket 536: Close finished workspace issues that only gained a managed description

- **ID**: ticket-536
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

A finished ticket stayed held when another synchronization had appended its managed description to the still open issue. The appended block looked like an edit by a person. PLF-44554 waited this way for ten hours. In addition, a ticket edited during a run failed the whole scheduled run (PLF-44614, PLF-44575).

## Acceptance criteria

- [x] AC-01: A finished ticket closes its open issue when the exact managed description block is the only difference.
- [x] AC-02: Any other difference in title or body, and an unfinished ticket, still counts as a remote change.
- [x] AC-03: `local_changed` is a transient alert; unknown codes stay hard.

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
