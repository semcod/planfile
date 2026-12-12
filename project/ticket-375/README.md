# Ticket 375: Partition sync state per repository and guard historical outbound creates

- **ID**: ticket-375
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-12

## Goal and scope

The fleet audit found two connected sync defects:

- One Planfile store can hold tickets for several GitHub repositories. The
  central store's legacy state was bound to `paxlet-com/willmux`, so syncing
  `PLF-34937`/`PLF-34938` to `subactor/platform` failed with
  `SyncStateRepositoryMismatch` before any provider call.
- Outbound sync selected every sprint and would create issues for every
  integration ticket without a mapping. `semcod/nxdo` alone had 2,811 blocked
  history tickets; a dry-run offered to create 2,984 issues.

This ticket partitions sync state by repository and refuses to create issues for
unmapped historical or terminal tickets while preserving updates for tickets
that already have a mapping.

## Acceptance criteria

- [x] Stores with two or more repositories use isolated state files; the legacy
      binding is retained for its recorded repository.
- [x] The central `paxlet-com/willmux` legacy state and `PLF-20821→566` mapping
      remain readable while `subactor/platform` uses a separate state.
- [x] Unmapped done/cancelled/skipped or `history-*`/`archive-*` tickets are
      skipped; mapped terminal tickets still update.
- [x] Dry-run follows the same guard and no longer lists historical creations.
- [x] `semcod/nxdo` outbound dry-run: **175 would create/update, 2809 skipped**
      (previously 2,984 would create).
- [x] 215 related tests pass; `ruff check` clean.
- [ ] Fleet timer can return to `--direction both` after merge (currently
      inbound-only).
- [ ] Central Planfile deployment/token and the six cross-repo tickets remain
      tracked by PLF-34939 (blocked by PLF-34972).

## Evidence

- `planfile/sync/state.py` — repository-scoped state path with legacy retention.
- `planfile/sync/outbound.py` — inactive unmapped create guard and `skipped`
  result.
- `planfile/cli/groups/sync/core.py` — records the sprint on loaded tickets.
- `tests/test_sync_state.py`, `tests/test_sync_receipts.py` — isolation,
  migration, guard, mapped-terminal update and dry-run coverage.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 72/100 |
| Complexity | L |
| Estimated effort | 66 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
