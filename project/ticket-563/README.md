# Ticket 563: Make the workspace recovery test independent of the shell umask

- **ID**: ticket-563
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Seeded read-only from Planfile ticket `PLF-44690` (https://github.com/semcod/planfile/issues/856).

SESSION_EXECUTION_AUTHORIZATION under the owner's request to complete
the existing projects and dependencies. Use disposable workspace fixtures.
Keep all product files and the enrollment permission check unchanged.

## Acceptance criteria

- [x] AC-01: The test passes under umask 002, 022 and 077 by setting the file mode explicitly.
- [x] AC-02: A separate assertion shows that a group-writable workspace.json is still refused.
- [x] AC-03: No product code is changed.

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
