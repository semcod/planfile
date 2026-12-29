# Ticket 464: Add isolated Validation Attestation -> Planfile acceptance mapping

- **ID**: ticket-464
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-29

## Goal and scope

- Added pure, stdlib-only, fail-closed `evaluate_attestation_acceptance_mapping()` in `planfile/acceptance_mapping.py` (`semcod.planfile/attestation-acceptance-mapping/v1`) covering payload scanning, criterion text/ID/fixture binding, Validation Attestation validity & anti-replay, code-review-only and self-review rejection, replay idempotence vs nonce conflict, explicit `owner_authorization`, and elapsed merge-to-decision calculation.
- Always emits `writes_live_store=false`, `grants_execution_authority=false`, `auto_import=false`, `acceptance_granted=false`, and `production_gate="HOLD"`.
- Added `tests/test_acceptance_mapping.py` covering positive, `READY_FOR_OWNER_AUTHORIZATION`, replay/conflict, stale commit, expired validity, wrong scope, tampered fixture, code-review-only, self-review, and secret/host-path/PAN cases.

## Acceptance criteria

- [x] AC-01: `ruff` and targeted `pytest` pass locally with zero live `.planfile` mutations.
