# Ticket 575: Extract inbound sync and index reconciliation phases

- **ID**: ticket-575
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-02

## Goal and scope

PLF-26084, semcod/planfile#727. SESSION_EXECUTION_AUTHORIZATION follows the owner request to continue the Planfile backlog.

Extract inbound synchronization and index repair phases while preserving deadline, cursor, mutation lock and snapshot boundaries.

## Acceptance criteria

- [x] AC-01: Keep projection and repair behavior stable across success and fallback cases.
- [x] AC-02: Verify the full suite, static checks and governance.

Python 3.13 in isolation passed 3552 tests with 33 skips and 17 warnings. The 223 targeted cases passed before and after refactoring, including unknown sprint selection and a byte-budget retry. Ruff passed on all four Python files. Mypy on the two modules with the runtime Python version, silent imports and missing third-party modules ignored reported 68 errors against 98 on a04d1c1. All 68 map to unchanged lines. The repository default invocation also hits dependency and Python-version errors.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 64/100 |
| Complexity | M |
| Estimated effort | 57 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
