# Ticket 396: Preserve local-only completion through recovery

- **ID**: ticket-396
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-16

## Goal and scope

Preserve explicit local-only completion through enqueue and recovery.

## Acceptance criteria

- [x] AC-01: An explicit no-sync completion is excluded from recovery. Pending work is cancelled and claimed work is fenced and marked for reconciliation. Explicit later sync restores eligibility.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 64/100 |
| Complexity | L |
| Estimated effort | 66 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->

## Verification

The CLI, completion recovery and retry suites passed 68 tests, including
both storage formats, queue-write failure, removed integration, and a
decision arriving after the worker read the ticket. The new claim check took
a median 0.202 ms in 100 local UriBus measurements.

A claimed attempt may already be sending or may race the final claim check.
The local journal reports cancel_requested instead of claiming cancellation.
Existing history without an explicit marker still requires separate review.
