# Ticket 577: Report installed Planfile versions and install a host command

- **ID**: ticket-577
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-02

## Goal and scope

Tell a stale package label from stale code for each Planfile installation of a host, and
install a release as the `planfile` command with a preview and a way back (PLF-46137).

## Acceptance criteria

- [x] AC-01: The report only reads, and an unreadable version is `unknown`.
- [x] AC-02: `install` and `rollback` change nothing without `--apply`.
- [x] AC-03: A failed installation keeps the earlier command.
- [x] AC-04: Inside the workspace the command stays isolated and does not update itself.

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
