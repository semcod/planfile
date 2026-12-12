# Ticket 375: Guard historical outbound creates in bulk sync

- **ID**: ticket-375
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-12

## Goal and scope

The fleet audit found 2,839 tickets carrying GitHub integration but no
ticket/state/receipt mapping. Only 15 are open/active; 2,824 are historical or
blocked, including 2,811 in `semcod/nxdo`. A bulk outbound dry-run offered 2,984
creations in that repository, so fleet `--direction both` would flood trackers
with issues for archived code-smell history.

This ticket adds an opt-in bulk guard: when no ticket/sprint is explicitly
selected, unmapped tickets in `history-*`/`archive-*` sprints are skipped.
Mapped history tickets still update, explicit selections still publish, and
supported VALLM/evidence publications remain publishable. The fleet timer is
inbound-only until this lands; after the fix it can return to `--direction both`.

Repository-scoped sync state (the second audit finding) is intentionally
deferred to PLF-34972 so this guard can land independently.

## Acceptance criteria

- [x] Bulk invocation skips unmapped `history-*`/`archive-*` tickets; no backend
      call and no local write occur for them.
- [x] Explicit `--ticket`/`--sprint` selections still publish archived tickets.
- [x] Mapped historical tickets still update/close their existing issue.
- [x] Supported VALLM/evidence publications are excluded from the guard.
- [x] The guard is opt-in (`skip_inactive_unmapped`) for direct callers; all
      existing sync behavior remains the default.
- [x] 458 related tests pass; `ruff check` clean.
- [ ] Fleet timer can return to `--direction both` after merge (currently
      inbound-only).
- [ ] Repository-scoped sync state and central deploy/token remain tracked by
      PLF-34972 / PLF-34939.

## Evidence

- `planfile/sync/outbound.py` — opt-in inactive-history create guard, skipped
  result property, private sprint routing without persisting it.
- `planfile/cli/groups/sync/core.py` — bulk selection detects explicit
  ticket/sprint scope; loads a non-persisted sprint map.
- `planfile/sync/operations.py` — forwards the opt-in guard and sprint map.
- `tests/test_sync_receipts.py` — history skip, mapped-history update, current
  terminal create, dry-run skip.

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
