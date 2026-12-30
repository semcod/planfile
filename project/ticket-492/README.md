# Ticket 492: Synchronize workspace tickets with verified GitHub routes

- **ID**: ticket-492
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-30

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION — implement the requested automatic GitHub synchronization. Run an enrolled workspace GitHub reconciler with verified routing, private coordination fallback, durable queue, alarms, isolated readback and explicit local-only tickets. Preserve ordinary repository synchronization.

## Acceptance criteria

- [ ] AC-01: Test synthetic round trips, restart, duplicate suppression, failures, privacy, local-only commands and conflicts. Verify live bindings without publishing test data.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 64/100 |
| Complexity | M |
| Estimated effort | 57 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
