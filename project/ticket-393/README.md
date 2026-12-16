# Ticket 393: Isolate API event tests and stabilize outbound deadline checks in Planfile CI

- **ID**: ticket-393
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-16

## Goal and scope

Use a real temporary store for dashboard events and a deterministic monotonic clock in outbound deadline tests. Verify event persistence and failure receipts without relying on disk speed.

SESSION_EXECUTION_AUTHORIZATION: user asked to continue testing and improving the Semcod ApiFit pilots, including Planfile validation.

## Acceptance criteria

- [x] AC-01: Synthetic dashboard events and their forensic history only affect a fresh per-test store.
- [x] AC-02: Assert successful and pending ticket sets against a deterministic deadline shared across sync phases.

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
| Estimated effort | 47 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
