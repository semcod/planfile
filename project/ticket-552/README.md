# Ticket 552: Find the installed Planfile version by package name

- **ID**: ticket-552
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Each `/health` request parsed the metadata of every installed Python package. On a machine with 572
packages this blocked the server for 1.2 to 2.2 seconds and made a test fail twice.

## Acceptance criteria

- [x] AC-01: The version lookup reads only the metadata of Planfile, and /health answers without a scan of the environment.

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
| Estimated effort | 52 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
