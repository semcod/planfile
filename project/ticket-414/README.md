# Ticket 414: Batch receipt index and skip no-op local disk writes during outbound sync reuse

- **ID**: ticket-414
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-21

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION: User authorized continuing autonomously to
eliminate per-ticket O(N*R) receipt JSONL parsing and redundant local YAML
rewrites during `outbound_publish` reuse.

## Acceptance criteria

- [x] AC-01: `receipts.py` exposes `successful_receipts_index()` so
      `sync_to_external()` loads successful receipts once per batch instead of
      re-reading `*.receipts.jsonl` per ticket.
- [x] AC-02: `sync_to_external()` skips redundant `sync_state.save_sync()`,
      `_save_sync_results()`, and no-op `record_receipt()` calls when mapping,
      ticket sync metadata, and latest receipt are already unchanged.
- [x] AC-03: Regression tests and `./project/governance-check.sh` pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 60/100 |
| Complexity | M |
| Estimated effort | 54 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
