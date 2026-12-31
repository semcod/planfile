# Ticket 510: Prevent repeated workspace identity markers when GitHub echoes a legacy issue description

- **ID**: ticket-510
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the owner's request to repair
autonomous delivery in the packages responsible and submit changes for
independent validation. Ten issue digests were reproduced by reading a
legacy body with a Planfile identity and sending that description back.
The provider appended an owned copy of the complete issue including its
identity marker. Downstream reconciliation then saw two identities.

Limit the fix to GitHub description handling and its regression tests.
Preserve existing external evidence, eligibility checks and ownership.
No remote issue repairs, ticket imports, policy changes or deployment.

## Acceptance criteria

- [x] AC-01: Keep an unchanged legacy body with one Planfile identity byte
  for byte on readback. A simultaneous state transition must still work
  without sending the body. Repeating the operation must be idempotent.
- [x] AC-02: Reject a stale or conflicting echoed identity before writing
  any field. Keep externally owned prose and evidence intact.
- [x] AC-03: Verify normal managed edits, marker recovery, reserved regions,
  retry readback and independent lifecycle changes still work.

## Local verification

All 157 targeted tests passed with the merged URIReactor policy.
This includes the state-only edit followed by reuse of the outbound
receipt, six conflicting inputs, and a later owned edit after readback.
Before the fix, offline fixture replay reproduced ten observed duplicate
body digests. No provider data was mutated during these checks.
Runtime adoption and existing issue repairs remain separate.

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
| Estimated effort | 51 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
