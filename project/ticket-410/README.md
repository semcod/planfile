# Ticket 410: Preserve distinct child identities when splitting deduplicated Planfile tickets

- **ID**: ticket-410
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under PLF-29431, observed while executing GitEv PLF-024 and PLF-026. Split a parent with a stable deduplication key into distinct children while preserving descriptive labels and explicit child identities. Ensure the decomposition never links the parent or an unrelated deduplicated ticket as its own child.

## Acceptance criteria

- [x] AC-01: Split a deduplicated parent into distinct children with correct sequential dependencies.
- [x] AC-02: Keep descriptive label inheritance and explicit child dedupe keys; reject a parent or duplicate child identity.
- [x] AC-03: Verify the original regression and existing decomposition tests.

## Verification

The regression reproduced against the previous source: both requested children resolved to the parent PLF-001, which then listed itself as a child and dependency. After the fix, the focused suite covering decomposition, graph fallback signals, dependency status and semantic analysis passed all 68 tests. Tests cover identity preservation, sequential ordering, explicit key collisions, unrelated existing identities and consistent linkage of valid children if a later identity is rejected. Ruff and the repository governance check passed.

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
