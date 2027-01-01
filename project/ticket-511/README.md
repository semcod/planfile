# Ticket 511: Use the native operational store receipt for read-only fleet audit identities

- **ID**: ticket-511
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the owner's request to diagnose
autonomy blockers and fix them in the responsible packages. The local
fleet audit read a different receipt filename from the one written by
Planfile. Two operational stores with twelve ticket observations had
different identities in the audit and the synchronization provider.

Limit the change to fleet identity lookup and its regression tests.
Keep the audit read-only. Exclude store initialization, issue changes,
external data, new proposal imports and deployment.

## Acceptance criteria

- [x] AC-01: Match the native synchronization identity for a canonical
  store and its operational copy, including every reported ticket.
- [x] AC-02: Keep unrelated stores distinct. Ignore unrecognized receipts
  and retain file size, symlink and invalid input safeguards.
- [x] AC-03: Verify repeatability and lack of effects with isolated data.
  Preserve local-only decisions, reference classification and HOLD.

## Local verification

The two regression cases failed on the parent. All 56 selected tests now
pass, including malformed, oversize and linked receipt checks. The
temporary test root uses a Git ceiling for the no-repository case.
A read-only comparison matched both operational stores and all twelve
reported ticket identities against the native synchronization state.
Production remains on HOLD.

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
