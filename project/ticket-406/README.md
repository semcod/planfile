# Ticket 406: Extract record preparation from index reconciliation

- **ID**: ticket-406
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-18

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION covers the requested refactoring, tests and
protected publication. Codex extracts the statement block. Cotutorial qualifies
selected regression tests. OneDev and the independent Validator retain the
existing delivery gates.

Separate canonical ticket lookup and upsert/delete preparation from
`reconcile_index`. Preserve source precedence, the repair budget, and the final
signature checks and index apply inside the existing lock.

GitHub issue [semcod/planfile#614](https://github.com/semcod/planfile/issues/614).

## Acceptance criteria

- [x] AC-01. Prepare the same index delta inside the existing repair boundary.
- [x] AC-02. Cotutorial verifies deleted tickets, the in-lock budget and sharded
  repair. Receipt `run_planfile-qualify-index-repair-refactor_3381ad4b`.
