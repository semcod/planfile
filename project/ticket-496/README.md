# Ticket 496: Keep the fleet audit running past unreadable directories

- **ID**: ticket-496
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

One directory without read permission stopped the whole `planfile sync fleet-audit`: it returned
only `UNREADABLE` with exit code 2. Development workspaces contain such directories, for example
data written by containers.

The scan now counts them under `scope_limitations`, continues with the other directories and
sets `scan_complete_within_declared_bounds` to `false`. An unreadable root gives no stores and an
incomplete scan.

The scan loop comes from the read-only patch in the Atlas ticket readback 0.1.5. Its separate
change of linked worktree detection is not included.

## Acceptance criteria

- [x] AC-01: An unreadable directory, store or explicit store leaves a visible gap and the other stores are audited.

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
