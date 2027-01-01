# Ticket 533: Exit with an error only for hard workspace sync alerts

- **ID**: ticket-533
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

The scheduled workspace synchronization ended as a failed service in every run, because tickets on hold and ordinary retries counted as errors. ticket-521 separated these classes in the report and left the exit code unchanged. The owner decided on 2027-01-01 that only hard errors fail the run.

## Acceptance criteria

- [x] AC-01: A scheduled run ends with exit code 2 only when a hard alert is present.
- [x] AC-02: Every alert stays in the printed report and in the status file.
- [x] AC-03: `--reconcile-create` still ends with exit code 2 for every alert.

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
