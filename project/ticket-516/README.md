# Ticket 516: Make the slow provider deadline test independent of host load

- **ID**: ticket-516
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

The test gave the whole command 0.25 seconds of real time and expected the limit to pass during
the provider call. On a busy host the limit passed earlier, in `resolve_selection`. That failed
the OneDev check of #784, which changes only the version (1 failed, 3134 passed).

Now only the slow provider moves the clock. The assertions and the product code are unchanged.

## Acceptance criteria

- [x] AC-01: The result does not depend on how long the earlier stages take.

| Check | Old test | New test |
| --- | --- | --- |
| 0.4 s delay added before `resolve_selection` | 2 failed, same error as in OneDev | 2 passed |
| Deadline check after the provider call removed | not run | 2 failed, as it should |
| Whole file, Python 3.11 and 3.12 | not run | 13 passed each |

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
| Estimated effort | 44 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
