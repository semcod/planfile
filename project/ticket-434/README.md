# Ticket 434: Reconcile closed GitHub issues with verified central ticket evidence (PLF-37181)

- **ID**: ticket-434
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-22

## Goal and scope

Implement multi-repository reconciliation between closed GitHub issues and their exact central Planfile tickets after merge evidence verification (`PLF-37181`, relates to `semcod/planfile#617`):

- Distinguish store (`store_identity`), repository, GitHub issue number, ticket revision, and sync direction in publication status readback and reconciliation bindings.
- Never grant independent approval or close tickets on unverified GitHub issue closures; require target-repository Git merge evidence and apply transitions with CAS (`expected_updated_at`) while preserving notes.
- Reject cross-store ticket ID collisions (`store_identity` mismatch) and support idempotent retries without creating duplicate GitHub issues.

## Acceptance criteria

- [x] AC-01: Publication status and reconciliation bindings distinguish `store_identity`, repository, issue number (including `sync.github.id`/`key`/`url`), revision, and sync direction.
- [x] AC-02: Unverified issue closures never grant approval or close tickets; verified closures apply atomically with CAS, preserve notes, and block cross-store collisions.
- [x] AC-03: Repeat runs, multi-store collisions without creating extra issues, CLI `--closed-issues-file`, `ruff`, `pytest`, `./project/governance-check.sh --no-cache`, and `wellman check` pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 72/100 |
| Complexity | L |
| Estimated effort | 69 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
