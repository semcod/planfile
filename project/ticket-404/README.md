# Ticket 404: Lost GitHub reply must not create a second issue

- **ID**: ticket-404
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-17

## Goal and scope

PLF-053, cotutorial/cotutorial#239.

SESSION_EXECUTION_AUTHORIZATION: User told the session to continue with this fix.

## Acceptance criteria

- [x] AC-01: After GitHub stores an issue but the reply is lost, or the process stops, the next attempt reuses that issue.
- [x] AC-02: Repeated lookups without a create still use the short negative cache.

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
