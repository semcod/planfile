# Ticket 369: Own .planfile in the governance workstream so its declarations can be governed

- **ID**: ticket-369
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-12

## Goal and scope

`.planfile/github.planfile.yaml` — the document that declares how this repository
talks to the GitHub issue tracker — belongs to **no workstream** in
`.governance/manifest.json`. `GOV-WORKSTREAM-003` therefore rejects every change
to it, which is why `GOV-PLANFILE-SYNC-002` („the integration does not enqueue
completed tickets") cannot be fixed: the only legal writer would be a workstream
that is not allowed to touch the file.

This ticket makes the declaration ownable, nothing more:

- `.governance/manifest.json`: `coordination.workstreams.governance.ownedPaths`
  gains `.planfile/*.planfile.yaml`, next to the already-owned
  `.planfile/**/*.fast.json`.
- No behaviour change: sprints stay owned by `infrastructure`, the rest of
  `.planfile/**` stays unowned, and nothing about the sync runtime moves.

## Acceptance criteria

1. `governance` owns every top-level `.planfile/*.planfile.yaml` integration
   document.
2. No path is claimed by two workstreams (`infrastructure` keeps
   `.planfile/sprints/*.yaml`).
3. `wellman check` reports no finding that this change introduced.
4. A follow-up ticket can declare `integrations.github.sync.enqueue_on_done: true`
   in the integration document and pass `GOV-WORKSTREAM-003`.

## Evidence

- `wellman check` in this worktree: the same pre-existing findings as `main`
  (`GOV-LOGS-MISSING`, `GOV-AUTHORITY-LIFECYCLE-MISSING`, `GOV-POA-MISSING`,
  `GOV-PLANFILE-SYNC-002`), none of them introduced here; `GOV-PLANFILE-SYNC-002`
  is the follow-up this ticket unblocks.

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
