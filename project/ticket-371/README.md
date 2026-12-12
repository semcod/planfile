# Ticket 371: Own errors in the governance workstream so the catalog can be added

- **ID**: ticket-371
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-12

## Goal and scope

`GOV-LOGS-MISSING` asks for an adopter-owned error catalog in `errors/README.md`.
The directory has **no workstream owner** in `.governance/manifest.json`, so any
ticket that tried to add the catalog hit `GOV-WORKSTREAM-003` first — the same
shape of blocker ticket-369 removed for `.planfile/*.planfile.yaml`.

This ticket only makes the path ownable:

- `.governance/manifest.json`: `coordination.workstreams.governance.ownedPaths`
  gains `errors/**`, next to the already-owned `.governance/**`.
- No catalog content is invented here; the follow-up ticket writes the real
  documents.

## Acceptance criteria

1. `governance` owns `errors/**`.
2. No path is claimed by two workstreams.
3. `wellman check` reports no finding introduced by this change.

## Evidence

- `wellman check` in this worktree: the same pre-existing findings as `main`
  (`GOV-LOGS-MISSING`, `GOV-AUTHORITY-LIFECYCLE-MISSING`, `GOV-POA-MISSING`);
  `GOV-AUTHORITY-LIFECYCLE-INVALID` is absent here because a linked worktree has
  no stale lease documents.
- `GOV-LOGS-MISSING` remains until the follow-up ticket adds `errors/README.md`
  and a catalog — it is now reachable instead of blocked.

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
