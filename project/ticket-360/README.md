# Ticket 360: Add read-only history ownership audit and CAS-fenced locator reconciliation

- **ID**: ticket-360
- **Owner**: agent:opencode
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-12
- **Issue**: https://github.com/semcod/planfile/issues/268

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION: user explicitly selected "Odłóż do stash i napraw #268" (2026-12-12) to implement the missing read-only reconciliation audit and bounded CAS-fenced native locator repair for `semcod/planfile#268` (following `ticket-237`'s atomic `Store.move_ticket` locator maintenance).

- Add `planfile/core/history_reconcile.py`:
  - `audit_history_ownership(store)`: read-only reconciliation report binding `locator_sha256`, per-ticket `record_sha256`, `state_digest` (CAS fence), unique/duplicate sprint owners, current/history state, restore metadata, and exact inconsistency classification (`missing_owner_unique_history_relocation`, `missing_owner_unique_active_restored`, `duplicate_owner`, `terminal_record_in_active_sprint`, `orphaned_locator_no_record`).
  - `reconcile_history_ownership(store, *, expect_digest, actor, reason, ticket_ids=None, apply=False)`: bounded native repair under `store.mutation_lock()` with strict `expect_digest` CAS check, explicit `actor`/`reason`, rollback on interrupted write, SODL/1 operational event logging, and fail-closed refusal for ambiguous duplicates, terminal tickets in active sprints, and orphaned locators with zero sprint records.
  - Preserves all sprint YAML files, ticket records, `history[]`, and `restored_from_history` metadata untouched without inventing completion evidence.
- Expose `planfile storage history-audit` and `planfile storage history-reconcile` in `planfile/cli/groups/storage/commands.py`.
- Add comprehensive tests in `tests/test_history_reconcile.py` covering empty owner archive, missing owner archive file, relocated unique history sprint, explicit authorized active restore, terminal-reopen refusal, stale current snapshot / duplicate identity refusal, orphaned locator refusal, concurrent CAS mismatch, interrupted write rollback, idempotent replay, sharded YAML backend, CLI commands, and Monag (`monag.resume`) compatibility.

## Acceptance criteria

- [x] AC-01: `audit_history_ownership()` produces deterministic hashes (`locator_sha256`, `record_sha256`, `state_digest`) and classifies every inconsistency without mutating any file.
- [x] AC-02: `reconcile_history_ownership()` atomically repairs only unambiguous locator drift under `mutation_lock()` + `expect_digest` CAS with rollback, SODL/1 audit trail, and strict refusal on duplicates, terminal active tickets, orphaned locators, and concurrent edits.
- [x] AC-03: Focused pytest suite (`tests/test_history_reconcile.py` + `tests/test_ticket_resume_archived.py`, 43 passed), `ruff check` (0 errors), real `monag.resume.planfile()` compatibility check, and `./project/governance-check.sh` (`GOV-PASS`) all pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 52/100 |
| Complexity | M |
| Estimated effort | 54 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
