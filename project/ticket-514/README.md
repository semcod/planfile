# Ticket 514: Prevent implicit GitHub publication of unbound finished tickets

- **ID**: ticket-514
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the owner's request to repair Planfile synchronization. A dry run selected 63 of 66 finished Atlas tickets without a GitHub binding. Keep unbound finished tickets out of incremental delivery. Preserve live, mapped and exact-receipt recovery paths. The implementation and tests use isolated state.

## Acceptance criteria

- [ ] AC-01: Dry run and apply skip done or canceled tickets with neither a GitHub binding nor exact successful evidence.
- [ ] AC-02: Keep direct, map-only and receipt-backed updates eligible. Preserve unrelated pending jobs.
- [ ] AC-03: Verify YAML and sharded YAML through the native incremental batcher.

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
