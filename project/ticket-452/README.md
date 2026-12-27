# Ticket 452: Bump planfile to 0.1.132 for PyPI release

- **ID**: ticket-452
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-27

## Goal and scope

Atlas r6.18.2, item 3: a new Planfile release that contains PRs #663, #664,
#665 and #666. PyPI still serves 0.1.131, which was built before them. This
ticket changes the version metadata only. The package is published from the
merged main commit, after this change is merged.

Depends on the test correction in ticket-453: three wheel capability tests
used the publication check and fail for a version that is not on PyPI yet.

## Acceptance criteria

- [x] AC-01: All version sources say 0.1.132 and the source-only check passes.
- [x] AC-02: The public check still reports 0.1.132 as newer than the
  published 0.1.131, and `release-metadata.json` does not claim otherwise.
- [x] AC-03: Release metadata, capability, readiness, identity and evidence
  revision tests pass in the locked environment.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 60/100 |
| Complexity | L |
| Estimated effort | 64 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
