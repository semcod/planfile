# Ticket 519: Add read-only per-ticket workspace GitHub observation verifier (PLF-44520)

- **ID**: ticket-519
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

Add a read-only, per-ticket workspace GitHub observation verifier
(`planfile/sync/workspace_observation.py`) reusing `planfile.sync.workspace`
and `planfile.sync.workspace_github` (`PLF-44520`). Verifies exact store identity,
repository ID, ticket ID, issue URL/PR check, and deduplication marker; returns
redacted machine-readable verdicts distinguishing `parity_confirmed` (including
`completed`/`not_planned`), `closure_lag`, `remote_drift`, `missing_mapping`,
`duplicate_binding`, `foreign_store_marker`, `pull_request_not_issue`, and
transient `read_unavailable` with zero writes, imports, or remote mutations.

Authority: `SESSION_EXECUTION_AUTHORIZATION` (`PLF-44520`, `grantId: owner-request:20261231-planfile-recurring-project-backlog-github-and-sequential-delivery`).

## Acceptance criteria

- [x] AC-01: Observes exact workspace store, repository ID, ticket, issue, and marker; flags foreign store with same ticket ID, duplicate bindings, and pull request in place of an issue.
- [x] AC-02: Distinguishes parity (including `completed`/`not_planned`), `closure_lag`, `remote_drift`, `missing_mapping`, and transient `read_unavailable` in redacted machine-readable JSON with no mutations.
- [x] AC-03: Deterministic tests in `tests/test_workspace_observation.py` cover open, done, canceled, closure lag, wrong issue/repo/store, duplicate binding, missing mapping, and unavailable service.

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
