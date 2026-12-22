# Ticket 431: Depend on procache instead of subactor-procache

- **ID**: ticket-431
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-22

## Goal and scope

The owner published the shared cache under the shorter name `procache` (0.2.0). Depend on it, so that planfile gets the shared quota gate (#643).

## Acceptance criteria

- [x] AC-01: The lock file contains `procache` 0.2.0 or newer and no `subactor-procache`; the suite passes with it.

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
| Estimated effort | 50 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
