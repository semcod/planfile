# Ticket 556: Verify GitHub close sync for archived tickets (PLF-44586)

- **ID**: ticket-556
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

Confirm that the GitHub outbound sync closes a mapped issue after completion and archival, skips unlinked history and keeps previews free of writes.

Use the real Planfile SDK, sprint storage, CLI dispatcher and GitHub adapter. Replace the provider calls with an in-memory issue and inspect the updates.

## Acceptance criteria

- [x] AC-01 — An unfiltered outbound sync closes exactly the linked issue after a real completion and move to history.
- [x] AC-02 — Preview leaves the existing issue open and sends no updates.
- [x] AC-03 — An archived ticket without a mapping causes no provider write on preview or sync.

## Remaining work

Follow-up under PLF-44586 after the test-only change lands. Show the planned close for a mapped archived ticket in the GitHub preview and check the message in both YAML formats.
The baseline preview incorrectly describes the mapped ticket as unmapped. This change only checks that previewing is safe.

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
| Estimated effort | 44 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->

## Verification

The 670 tests across 21 files include the eight new cases. All passed locally.
In a separate network-isolated run, the tests detected all four simulated
faults in both storage layouts. These faults hid archived tickets, selected
another issue number, wrote during preview, or tried to publish unlinked history.
The preview still skips a linked issue in its output. PLF-44586 remains open
for that correction.
