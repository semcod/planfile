# Ticket 430: Fix sync retry completion resurrection and DSL set labels (#579)

- **ID**: ticket-430
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-22

## Goal and scope

Fix `semcod/planfile#579`:
1. Prevent `reconcile_completions` / `planfile sync retry` from resurrecting historical `done` tickets already covered by durable `succeeded` receipts or resetting `succeeded` retry records on metadata/digest drift, and add `--no-recover-completions` to `planfile sync retry`.
2. Parse single-value, comma-separated, and bracketed list modifiers (`labels`, `tags`, `files`, `tagi`) consistently in `DSLParser`, validate ticket updates before writing to YAML/sharded storage, and tolerate legacy stringified `labels` in `publish_intent()`.

Owned paths:
- `planfile/sync/receipts.py`
- `planfile/sync/completion.py`
- `planfile/cli/groups/sync/commands.py`
- `planfile/dsl/parser.py`
- `planfile/core/store.py`
- `planfile/core/store_tickets.py`
- `tests/test_sync_completion.py`
- `tests/test_sync_retry_cli.py`
- `tests/test_sync_receipts.py`
- `tests/test_dsl.py`

## Acceptance criteria

- [x] AC-01: `reconcile_completions` preserves terminal `succeeded` retry records and skips `done` tickets already covered by durable `succeeded` receipts; `--no-recover-completions` opts out of historical completion scanning.
- [x] AC-02: `DSLParser` parses single/bracketed/CSV `labels` as `list[str]`, `Store.update_ticket` rejects invalid ticket updates before writing disk files, and `publish_intent` normalizes legacy string `labels`.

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
| Estimated effort | 75 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
