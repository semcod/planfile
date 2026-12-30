# Ticket 479: Check the copied admission rules without the Autonomy source

- **ID**: ticket-479
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-30

## Goal and scope

PR #696 was merged before its last test-only commit. That commit replaces a skipped
test with a recorded digest of the copied Autonomy rules (#694).

## Acceptance criteria

- [x] AC-01: The copied rules are checked with and without an Autonomy checkout, and no test is skipped.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 48/100 |
| Complexity | M |
| Estimated effort | 47 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
