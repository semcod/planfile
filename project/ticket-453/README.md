# Ticket 453: Run wheel capability tests in source-only scope

- **ID**: ticket-453
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-27

## Goal and scope

Three tests in `tests/test_release_capabilities.py` measure a candidate wheel,
but they called the publication check. They failed as soon as the source
version was newer than the published one, so a release could not be merged
before it was on PyPI. PR #666 added the source-only scope and moved the other
callers to it. This ticket moves these three tests.

## Acceptance criteria

- [x] AC-01: The tests pass for the current version and for an unpublished
  0.1.132 candidate.
- [x] AC-02: The publication check and its own tests are unchanged.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 48/100 |
| Complexity | M |
| Estimated effort | 44 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
