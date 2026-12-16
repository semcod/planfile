# Ticket 395: Expose scoped retry through the Planfile CLI

- **ID**: ticket-395
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-16

## Goal and scope

Expose ticket selection for retry execution, dry runs and status.

## Acceptance criteria

- [x] AC-01: Repeated --ticket selects only those tickets for retries, previews and status, while invocations without it retain their behavior.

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

## Verification

The retry and CLI suites passed 23 tests. The new test exercises an actual
scoped dry run, repeated ticket selection and status filtering. The installed
Wellman reports a linked-worktree authority finding. The current authority
checker accepted the declared lease.
