# Ticket 451: Validate Planfile release source before public publication

- **ID**: ticket-451
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-27

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION covers the operator's request to continue
Atlas r6.16 P0 and qualify the Planfile release containing PRs #663–665.

The package tests call the published-availability check on the source
checkout. As a result a new version cannot be tested as a release candidate
while the registry still holds the previous version. Use the same source
metadata checks in release-candidate CI and keep the explicit availability
check for consumers that need a published version.

## Acceptance criteria

- [x] AC-01: Source metadata validation accepts a consistent unpublished
  candidate and rejects mismatched source or runtime version metadata.
- [x] AC-02: Existing public availability checks reject a source version
  that is newer than the registry or the explicit offline registry record.
- [x] AC-03: The repository release tests and CI readiness check run source
  validation. Source-only output makes its verification scope explicit.

## Verification

The two candidate checks failed on the previous implementation. After the
change, all 60 release metadata, CI readiness, version identity and release
capability tests passed. The source-only CLI reports `check_scope: source`
with no published version. The offline availability CLI keeps its separate
publication check against the recorded registry version.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 64/100 |
| Complexity | L |
| Estimated effort | 65 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
