# Ticket 351: Keep the production-alert triage regression after the sprint queue untracking

- **ID**: ticket-351
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-09

## Goal and scope

Untracking `.planfile/sprints/` (ticket-350, #501) removed the repository sprint
file from every checkout, so
`tests/test_alerts_triage.py::test_triage_against_real_current_sprint_file`
self-skipped and the production-alert triage regression silently stopped running
in CI.

The repository sprint record is now the reviewed snapshot at
`.github/fixtures/planfile-terminal-records/current.yaml`, which carries the
same six production alerts, so the regression reads that snapshot instead. The
assertions, the triage engine and the purpose of the test are unchanged.

## Acceptance criteria

- [x] AC-01: The production-alert triage regression runs against the tracked repository sprint snapshot instead of skipping.
- [x] AC-02: The focused test, the full suite and the repository governance check pass for the exact branch head.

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
