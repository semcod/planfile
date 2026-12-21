# Ticket 417: Rotate recently failed fleet repositories behind unsynced peers using procache backoff

- **ID**: ticket-417
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-21

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION: User authorized continuing autonomously to
prevent permanently failing repositories (e.g. 404 or active CAS collisions)
from starving `--max-projects` slots in every hourly `planfile sync fleet` run.

## Acceptance criteria

- [x] AC-01: `sync_fleet()` records non-rate-limit repository sync failures in a
      bounded `procache` `SQLiteResponseCache` TTL store and sorts using
      `max(last_synced, last_failed_attempt)` so recently failed repos rotate
      behind unsynced peers in the same lane.
- [x] AC-02: Successful sync clears the failure backoff entry; `dry_run` and
      rate-limit/cooldown stops never record failure backoff.
- [x] AC-03: Regression tests and `./project/governance-check.sh` pass.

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
