# Ticket 398: Split _update_local_ticket into field, lookup, merge and apply helpers

- **ID**: ticket-398
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-16

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the user request to refactor semcod libraries with GitEv (programme wave B). _update_local_ticket was a 96-line hotspot; GitEv's deterministic extraction found the block boundaries, inputs and outputs, and the helpers were then typed by hand.

## Acceptance criteria

- [x] AC-01: _update_local_ticket delegates to four typed helpers: inbound fields, local lookup, state merge and the store or in-memory update.
- [x] AC-02: Behaviour is unchanged: the full suite passes (2585 passed, 23 skipped), ruff passes and mypy reports no new errors in the module.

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
