# Ticket 520: Add read-only ticket dependency and dispatch-right observation (PLF-44524)

- **ID**: ticket-520
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

Add a read-only dependency and dispatch-authority explanation module
(`planfile/cli/groups/ticket/dependency_observation.py`, `PLF-44524`) reusing
`planfile.cross_store_deps` and `planfile.core.claim_receipts`. Separates
execution `ready` state, prerequisite resolution (distinguishing `completed`,
`open`, `missing`, `inaccessible`, `ambiguous`, and `cycle` across origin and
qualified cross-store refs without conflating equal numeric IDs), and recorded
dispatch-authority flags. Never issues a grant or takes a lease.

Authority: `SESSION_EXECUTION_AUTHORIZATION` (`PLF-44524`, `grantId: owner-request:20261231-planfile-recurring-project-backlog-github-and-sequential-delivery`).

## Acceptance criteria

- [x] AC-01: Resolves local predecessors against their origin store and qualified `external_blocked_by` refs via `cross_store_deps`, distinguishing completed, open, inaccessible, missing, and ambiguous entries without conflating equal numeric IDs.
- [x] AC-02: Explains ready state, unresolved dependencies, and dispatch authority separately, failing closed on cycles or incomplete lookups without issuing grants or leases.
- [x] AC-03: Deterministic tests in `tests/test_dependency_observation.py` cover a 3-ticket chain before/after first closure, cycle, missing predecessor, equal numeric IDs across stores, inaccessible/ambiguous refs, and ready without dispatch authority.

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
| Estimated effort | 59 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
