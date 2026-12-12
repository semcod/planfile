# Ticket 370: Declare enqueue_on_done so completed tickets always reach the issue tracker

- **ID**: ticket-370
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-12

## Goal and scope

The GitHub integration declared `repo`, `token`, labels and an issue template, but
never said that a **completed** ticket must be pushed to the tracker. `planfile
ticket done` now enqueues the status change (ticket-365), yet the declaration that
guards this contract was missing, so `GOV-PLANFILE-SYNC-002` kept the omission
visible — and nothing prevented a future edit from dropping the behaviour again.

- `.planfile/github.planfile.yaml`: declare
  `integrations.github.sync.enqueue_on_done: true`, with a comment tying it to the
  behaviour implemented in ticket-365.
- Nothing else: no runtime change, no new dependency, no trust expansion.

## Acceptance criteria

1. `integrations.github.sync.enqueue_on_done` is `true`.
2. `wellman check` no longer reports `GOV-PLANFILE-SYNC-002`.
3. The change is legal for the `governance` workstream (ticket-369 gave the file
   an owner).

## Evidence

- `wellman check` in this worktree: `GOV-PLANFILE-SYNC-002` is gone; only the
  pre-existing local findings remain (`GOV-LOGS-MISSING`,
  `GOV-AUTHORITY-LIFECYCLE-MISSING`, `GOV-POA-MISSING`), none of them related to
  this file or introduced here.
- End-to-end behaviour already proven in ticket-365: `planfile ticket done PLF-007`
  closed `semcod/retire#9` with no manual sync.

## Acceptance criteria

- [ ] AC-01: Scope is approved by a human owner.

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
| Estimated effort | 47 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
