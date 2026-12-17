# Ticket 405: Separate inbound sync snapshot and provider fetch

- **ID**: ticket-405
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-17

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION covers the requested refactoring, tests and
protected publication. GitEv performs deterministic extraction, Codex reviews
and integrates the output, and Cotutorial qualifies targeted flows. OneDev and
the independent Validator retain the repository's required gates.

Extract local snapshot preparation and the cursor-bound provider fetch from
`sync_from_external`. Keep the projection order and existing compatibility
paths. This is the inbound sync item in the
[GitEv refactoring programme](https://github.com/semcod/gitev/blob/main/docs/refactoring/gitev-refactoring-status-2026-12-17.md).

GitHub issue [semcod/planfile#612](https://github.com/semcod/planfile/issues/612).

## Acceptance criteria

- [x] AC-01. Inbound sync delegates to named helpers while preserving legacy
  writeback, SDK revision checks, provider failure handling, deadline stages
  and cursor advancement.
- [x] AC-02. The same six cursor, deadline and revision tests pass before and
  after the extraction.

GitEv's extraction receipt records both statement ranges and their inputs and
outputs. Cotutorial recorded the baseline in
`run_planfile-qualify-inbound-sync-baseline_77dce48f` and the candidate in
`run_planfile-qualify-inbound-sync-refactor_d8383c62`.
