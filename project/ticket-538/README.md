# Ticket 538: Give due workspace sync actions a fair turn

- **ID**: ticket-538
- **Owner**: agent:claude-code
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

A run of the workspace sync may write only a few times. It always handled the
current sprint first, so new tickets used the limit and an older ticket of the
backlog waited again, each time longer (PLF-44624, #825).

Tickets that were deferred only because of this limit and are due now go first,
longest wait first. They use at most half of the writes (all of them when the
limit is 1); then other work follows, and unused writes return to the waiting
tickets. The limit, due times, holds and checks before a write do not change.

One case stays as it was: a labelled GitHub issue that is not yet a ticket has
no journal entry, so it has no recorded wait. It now comes before the second
group of waiting tickets.

SESSION_EXECUTION_AUTHORIZATION: the owner approved PLF-44624 on 2027-01-01.

## Acceptance criteria

- [x] AC-01: After five deferrals an old ticket is written while new work keeps arriving; a closing and an unbound issue both progress.
- [x] AC-02: The limit, due times and holds are kept, the order is fixed, nothing is created twice and new work is not starved.
- [x] AC-03: Lost reply, repeated run, busy or altered ticket, limit 0 and dry run behave as before.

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
