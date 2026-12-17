# Ticket 399: Close open tickets with a landed completion declaration

- **ID**: ticket-399
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

CoTutorial PLF-040 / A05 (cotutorial/cotutorial#211). Twelve CoTutorial
tickets stayed `open` after their pull requests were merged, because
`planfile ticket reconcile` scans only `in_progress` tickets.

Closing every mentioned ticket would be wrong: READMEs cite Planfile IDs as
context, and some tickets needed two pull requests. The author now states
completion in `project/ticket-NNN/README.md` with a `Completes` list item that
names one or more IDs. `planfile ticket reconcile --include-open` closes an
`open` ticket only when that line is present on the target branch, and records
the merge evidence. Without `--apply` it only reports.

The exact syntax is documented in `planfile/reconcile_open.py`. Only the
Planfile's own repository is read, because the same ID can name another ticket
elsewhere. Scheduling the command is separate.

## Acceptance criteria

- [x] AC-01: A landed declaration closes each named `open` ticket with receipt, commit and native ticket ID.
- [x] AC-02: A mention, a partial statement, an unmerged branch and an uncommitted file close nothing.
- [x] AC-03: Default behavior is unchanged without `--include-open`; `--fleet` with it is refused.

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
| Estimated effort | 54 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
