# Ticket 441: Back off ticket index rebuilds instead of double-rebuilding under write bursts

- **ID**: ticket-441
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-26

## Goal and scope

Prevent ticket index rebuild livelocks under sustained write bursts in
`planfile/core/store.py`:
- When `force=False` and `signature_before != signature_after` with
  `reconcile_index()` returning `None`, do not immediately escalate to a second
  full rebuild inside the same lock acquisition.
- Replace the flat `5.0 s` deferral with capped exponential backoff
  (`5s -> 10s -> 20s -> 40s -> 60s`) for both
  `ticket_index_sources_changed_during_rebuild` and `ticket_index_rebuild_busy`,
  resetting on successful incremental reconcile or clean rebuild.
- Preserve the bounded 2-attempt retry for explicit `force=True` callers.

Add regression tests in `tests/test_index_rebuild_contention.py`.

## Acceptance criteria

- [x] AC-01: Targeted index contention and repair pytest suites and `./project/governance-check.sh --actor agent` pass.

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
