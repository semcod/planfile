# Ticket 493: Apply fleet continuity discovery, eligibility and fleet-audit command (G29)

- **ID**: ticket-493
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-30

## Goal and scope

Apply the Atlas r6.84 P0 `planfile-fleet-continuity.patch` for Gate G29:
1. Keep explicit Git repositories eligible for single-repo discovery without silently synchronizing a shared non-Git container root to one repo.
2. Add read-only `planfile sync fleet-audit ROOT --depth 5 --summary` reporting integration omissions, unverified targets, duplicate ID conflicts, exclusions, and limits without exposing ticket titles, descriptions, or credentials.
3. Select authoritative physical source before integration filtering and prevent empty native eligible sets from falling back to legacy examples.
4. Report discovered, selected, and batch-cap deferred counts in fleet sync.

## Acceptance criteria

- [x] AC-01: Patch applies cleanly on `origin/main` (`0965268`).
- [x] AC-02: Targeted tests (`tests/test_fleet_scope_continuity.py`, `tests/test_fleet_sync.py`) pass.
- [x] AC-03: `./project/governance-check.sh` passes with 0 errors.
- [x] AC-04: Read-only `planfile sync fleet-audit` runs cleanly on the workspace root.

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
| Estimated effort | 60 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
