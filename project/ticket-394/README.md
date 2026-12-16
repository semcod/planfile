# Ticket 394: Bound and expose completion recovery scope before GitHub publication

- **ID**: ticket-394
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-16

## Goal and scope

Scope completion recovery and expose the total candidate count in dry runs.

## Acceptance criteria

- [x] AC-01: Scoped retries only recover requested tickets. Dry runs report their full candidate count while retaining the bounded plan.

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
| Estimated effort | 54 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->

## Verification

The completion suite passed 38 tests, including scoped recovery and the full
dry-run count in both storage formats. The retry and CLI suites passed 22 tests.
The governance check passed. The host Wellman reports an authority-lifecycle
finding for linked checkouts with its installed version.
