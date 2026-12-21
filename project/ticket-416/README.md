# Ticket 416: Hoist sprint and history lookup tables in _freeze_observed_updated_at to eliminate O(N*S) scans

- **ID**: ticket-416
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-21

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION: User authorized continuing autonomously to
eliminate the 29.7s O(N*S) disk/glob bottleneck in `_freeze_observed_updated_at`
on large repositories like `maskservice/c2004`.

## Acceptance criteria

- [x] AC-01: `_freeze_observed_updated_at()` hoists `store._history_locations()`
      and `store._all_sprint_ids()` once per call instead of invoking them per
      ticket via `_ordered_sprints_for_ticket()`.
- [x] AC-02: Regression test verifies `O(1)` calls to `_history_locations` /
      `_all_sprint_ids` and exact lookup order parity.
- [x] AC-03: Targeted tests and `./project/governance-check.sh` pass.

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
