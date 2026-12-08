# Ticket 346: Disable incremental since filter when direction both observes mapped GitHub states

- **ID**: ticket-346
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-08

## Goal and scope

Disable the incremental `since` query filter inside `sync_from_external` when
unscoped bidirectional GitHub sync (`direction == "both"`) needs full current
remote lifecycle states in `_InboundObservation.states` to reconcile mapped
local tickets without spuriously deferring unchanged mappings as unobserved.

Allowed implementation scope:
- `planfile/sync/operations.py` (`incremental_since: bool = True` keyword parameter on `sync_from_external`)
- `planfile/cli/groups/sync/core.py` (pass `incremental_since=False` when unscoped `direction == "both"` has mapped tickets)
- `tests/test_sync_bidirectional_order.py` (regressions for unchanged mappings with existing `inbound_cursor_at` and genuinely omitted remote issues)

## Acceptance criteria

- [x] AC-01: Unscoped `direction == "both"` with an existing `inbound_cursor_at` observes unchanged mapped remote issues and completes without spurious `Deferred N mapped ticket(s)` / `typer.Exit(2)`.
- [x] AC-02: Genuinely omitted or lifecycle-conflicting mapped remote issues still fail closed with `typer.Exit(2)`, and `--direction from` incremental behavior remains unchanged.
- [x] AC-03: Targeted bidirectional/incremental/fleet sync tests and repository governance checks pass.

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
| Estimated effort | 54 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
