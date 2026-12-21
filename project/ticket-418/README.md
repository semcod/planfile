# Ticket 418: Preserve typed Willman health refactoring contract and explicit tests in Planfile

- **ID**: ticket-418
- **Owner**: antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Workstream**: application

## Goal and scope

Deliver `PLF-29432` by preserving Willman/Koru health-refactoring metadata cleanly across Planfile SDK, flat/sharded YAML storage, CLI, and REST API:
1. Preserve `origin`, `title`, `inputs.allowed_tests`, `inputs.max_verify_retries`, and strict `inputs.health_refactor` (`HealthRefactorContract` with `origin`, `target_file`, `symbol`, `snapshot_sha256`, `allowed_tests`, `source_ticket_id`, `source_repository`) alongside `provider`, `expect_files_changed`, `verify_profile`, and `patch_mode`.
2. Enforce `extra="forbid"`, relative repository path validation, digest format validation, and cross-field consistency (`origin`, `files`, `allowed_tests`).
3. Expose `validate_health_refactor_readiness(ticket)` so missing `origin`, target scope, or explicit tests report structured missing-data codes without guessing an executor, while legacy tickets remain unaffected.

## Acceptance criteria

- [x] AC-01: Typed `origin`, `title`, `allowed_tests`, `max_verify_retries`, and `health_refactor` survive SDK, store (flat + sharded), CLI, and REST API round-trips with `provider`, `expect_files_changed`, and `verify_profile` intact.
- [x] AC-02: Invalid paths, unknown extra keys, bad digests, and mismatched consistency fields fail strictly; incomplete health contracts report explicit missing-data reasons.
- [x] AC-03: Legacy tickets without health-refactor fields do not gain implicit defaults and remain valid.
- [x] AC-04: Pass `tests/test_health_refactor_contract.py`, `tests/test_ticket_koru_repair_contract.py`, `tests/test_public_contracts.py`, `tests/test_partial_ticket_update.py`, and `./project/governance-check.sh --base main`.
