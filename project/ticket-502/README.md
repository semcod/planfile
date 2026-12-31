# Ticket 502: Refresh the locked goal version for Planfile workspace recovery CI

- **ID**: ticket-502
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION from the owner’s 2026-12-31 request to implement the Atlas r6.85 proposals. Continuation of FBB-13 under PLF-44463 covers the specific goal lock required by the freshness gate on PRs 771 and 772, with other dependencies unchanged. Independent validation required.

## Acceptance criteria

- [x] AC-01: uv lock --check and goal dependencies --check passed. A parsed lock comparison confirmed that only goal version and its two artifact entries changed.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 40/100 |
| Complexity | M |
| Estimated effort | 40 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->

## Checks

Release availability, capabilities and fleet scope continuity tests passed locally. The parsed lock retains all 124 packages. No change to dependency constraints or the host runtime.
