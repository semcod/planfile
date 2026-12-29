# Ticket 468: Gate typed criterion acceptance persistence on evidence journal CAS

- **ID**: ticket-468
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-29

## Goal and scope

- Reserve `CRITERION_ACCEPTANCE_COLLECTION = "criterion_acceptance"` and add strict fail-closed model `CriterionAcceptanceRecord` in `planfile/core/models/ticket.py` aligned with `evaluate_attestation_acceptance_mapping()`.
- Enforce the fail-closed criterion-acceptance persistence gate in `Store.append_ticket_evidence()` (`planfile/core/store.py`) reusing the existing `mutation_lock()`, idempotent replay, `_next_updated_at` CAS, and `.planfile/evidence/{ticket_id}.jsonl` journal without modifying `operations/dockuri.json` or any live `.planfile` store.
- Forward optional `expected_updated_at` through `TicketEvidenceAppendRequest` and `POST /tickets/{ticket_id}/evidence` in `planfile/api/server.py`, mapping `TicketUpdatedAtConflictError` to HTTP `409 Conflict`.
- Verify exclusively with `tmp_path` unit and FastAPI `TestClient` tests in `tests/test_ticket_evidence.py`.

## Acceptance criteria

- [x] AC-01: `CRITERION_ACCEPTANCE_COLLECTION` and `CriterionAcceptanceRecord` enforce schema, non-empty/host-path-free fields, `criterion_id` digest suffix, `validation://attestation/` prefix, reviewer/author separation, UTC timestamps, and `decided_at >= merged_at`.
- [x] AC-02: `Store.append_ticket_evidence()` enforces mandatory `expected_updated_at` CAS, `idempotency_key == nonce`, `criterion_sha256` membership in `ticket.acceptance_criteria`, ticket scope consistency, and exact canonical `receipt_digest` match while preserving terminal `done` / archived sprint tickets and idempotent replay.
- [x] AC-03: `POST /tickets/{ticket_id}/evidence` forwards `expected_updated_at` and returns HTTP `409` on `TicketUpdatedAtConflictError` and HTTP `422` on missing CAS or invalid `criterion_acceptance` payloads.
- [x] AC-04: `ruff`, targeted `pytest` (`106 passed in 27.72s`), `wellman check` (`0 error(s)`), and `./project/governance-check.sh` (`GOV-PASS`) pass with zero live `.planfile` mutations.
