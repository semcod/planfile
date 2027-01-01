# Ticket 542: Record installed versions and sync alert classes

- **ID**: ticket-542
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Record which Planfile version each environment and scheduled service of the development host runs (PLF-44587), and describe the alert classes of the workspace sync in its guide (PLF-44615).

## Acceptance criteria

- [x] AC-01: The report names package metadata, running code, source revision and consumers for each installation.
- [x] AC-02: The guide describes transient, held and hard alerts and the exit code of scheduled and single recovery runs.
- [x] AC-03: The documentation check of wellmanifest/docs passes for the report.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 56/100 |
| Complexity | M |
| Estimated effort | 47 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
