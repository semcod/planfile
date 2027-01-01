# Ticket 544: Pilot a ticket due time relative to a confirmed event

- **ID**: ticket-544
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Pilot the reuse of URT in Planfile with one narrow case: a due time such as "48 hours after
this pull request is merged". The ticket waits without a date until someone confirms the event
with its time and a reference to the evidence.

The pilot is informative. It does not change scheduling, status, priority or dispatch.

## Acceptance criteria

- [x] AC-01: A ticket with a relative due rule has no date until its event is confirmed, and then the date comes from uritime-urt.
- [x] AC-02: A confirmed event time cannot be changed, and an unproven or future event is refused.
- [x] AC-03: Without uritime-urt the other commands work as before, and the due commands explain what is missing.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 56/100 |
| Complexity | M |
| Estimated effort | 57 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
