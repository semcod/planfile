# Ticket 373: Declare the planfile change process as a deterministic POA

- **ID**: ticket-373
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-12

## Goal and scope

`GOV-POA-MISSING` asks this repository for a deterministic plan-of-action process.
The honest document already exists as prose in `AGENTS.md`; this ticket makes it
machine-readable instead of inventing a second process.

`.governance/poa.json` (`wellmanifest.poa/v1`) declares one process,
`planfile.change-delivery`, with seven steps whose dependencies form a DAG:

```
allocate → implement → validate → publish → integrate → release
                                  ↘ record ↗
```

Each step carries the command that performs it and the outcome that falsifies it,
plus four invariants: dependency order, lease identity as the only write
authority, a failed validation never advancing to publication, and no deletion of
unknown work to make the process look finished.

## Acceptance criteria

1. `.governance/poa.json` validates as `wellmanifest.poa/v1` (unique step ids,
   declared actions, acyclic dependencies, no unknown references).
2. Every step mirrors a rule that `AGENTS.md` already states — no new process is
   introduced.
3. `wellman check` no longer reports `GOV-POA-MISSING`.

## Evidence

- `wellman check` in this worktree after the change: `GOV-POA-MISSING` is gone. The
  only remaining error is `GOV-AUTHORITY-LIFECYCLE-MISSING`, which appears because a
  linked worktree carries no `.subactor/leases` directory; the primary checkout
  reports none.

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
