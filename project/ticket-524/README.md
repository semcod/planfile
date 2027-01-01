# Ticket 524: Prime verified GitHub identity for standalone observation CLI (PLF-44550)

- **ID**: ticket-524
- **Owner**: codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

PLF-44550 / #798 follows the acceptance regression observed on the integrated
revision of #792. Confirm the repository identity before the first standalone
issue read. Keep workspace synchronization, enrollment and publication policy
outside this change.

SESSION_EXECUTION_AUTHORIZATION: the owner requested autonomous repair and
verification of Planfile bindings. Production remains on HOLD.

## Acceptance criteria

- [x] AC-01: Prove parity for open and completed issues through the CLI and the real provider with simulated transport.
- [x] AC-02: Refuse mismatched repository, ID, visibility and permissions before the issue read.
- [x] AC-03: Confirm read-only behavior, unchanged local tickets and redacted transport failures.

The CLI regression initially returned two repository errors for valid bindings.
The corrected CLI confirmed both. On the delivery checkout the workspace suite
passed 65 tests with four skips. The isolated CLI replay also confirmed the
two owner-requested issue mappings in a five-pair sample with simulated
transport. This records local acceptance evidence for independent review.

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
