# Ticket 559: Preview GitHub closes for archived Planfile tickets (PLF-44586)

- **ID**: ticket-559
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

Show which GitHub issue an archived ticket would close during an outbound dry run. This completes the preview criterion of PLF-44586 in #817 after #857.

Reuse outbound ID resolution and GitHub status projection with the local repository binding and a snapshot of the ticket map. Keep the existing write path and sync result format.

## Acceptance criteria

- [x] AC-01 — Preview a mapped completion in both YAML layouts, in full and filtered runs. Identify the issue and keep preview free of provider actions.
- [x] AC-02 — Resolve locally stored and legacy links in a bounded batch. Avoid promising a close for invalid, ambiguous or missing bindings.
- [x] AC-03 — Preserve normal writes, other providers and active ticket previews. Recheck the existing outbound and archival tests.

## Reproduction

Both YAML layouts showed an unmapped skip for a linked ticket in history. The same selection closed issue #42 in a provider double. A local batch of 64 state mappings skipped all 64 in preview.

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

## Verification

All 685 tests in the 21 selected files passed, including 23 archive regression
cases. Another 101 workspace tests passed with standard pytest temporary paths.
With a custom temporary directory, three HTTP mocks intercepted Git calls
on both the previous version and this change. PLF-44712 tracks that failure.

In the isolated CLI test, a mock provider confirmed one update to the issue
named by the preview in both storage layouts. Unlinked history produced no
writes. Reopening the workspace journal produced no duplicate writes.
The 64-ticket preview used one snapshot for the batch. The regression tests
detected all nine simulated faults.
