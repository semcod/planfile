# Ticket 362: Prioritize new unmapped tickets in incremental sync and skip inbound on no-sync

- **ID**: ticket-362
- **Owner**: agent:opencode (`SESSION_EXECUTION_AUTHORIZATION`)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-12
- **Issue**: semcod/planfile#511 (`PLF-29390`)

## Goal and scope

Addresses `semcod/planfile#511` (`PLF-29390`, incremental outbound creation priority):
`planfile sync github --direction to --incremental` previously claimed queued jobs in alphabetical `ticket_id` order (`ORDER BY next_attempt_at, ticket_id`), causing newly created local tickets without a remote GitHub issue (e.g. `TWIN-011`, `PLF-*`) to starve behind updates to already-mapped `GITHUB-*` tickets within the default `max_tickets=2` batch.

(Note: the separate `--no-sync` inbound-skip follow-up in `planfile/cli/groups/ticket/commands.py` is kept disjoint from active sibling `ticket-358` / `ticket-357` scope per `GOV-WORKTREE-OVERLAP-002`.)

## Acceptance criteria

- [x] AC-01: `sync_incremental()` and `drain_retries()` prioritize dirty tickets without an external GitHub issue ID ahead of updates to already-mapped issues within the bounded `max_tickets` budget (both in `dry_run` and live delivery), while preserving existing exclusion of unrouted tickets and cooldown/rate-limit guarantees.
- [x] AC-02: Regression tests in `tests/test_sync_incremental.py`, `ruff`, and `./project/governance-check.sh` pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 64/100 |
| Complexity | M |
| Estimated effort | 60 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
