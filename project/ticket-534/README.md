# Ticket 534: Retire the retry of a finished ticket without a GitHub route

- **ID**: ticket-534
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

A finished ticket that no longer has a GitHub route stayed in the retry queue. Every later retry ended with `sync_retry_ticket_route_missing` and failed the scheduled service. Two tickets in subactor/onedev-agent reached 40 attempts.

## Acceptance criteria

- [x] AC-01: A done or canceled ticket without a GitHub route leaves the queue and is listed as cancelled.
- [x] AC-02: An unfinished ticket without a route still reports the missing route.
- [x] AC-03: A route added later can queue the ticket again.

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
