# Ticket 469: Unwrap ticket-evidence-event envelopes in criterion acceptance readback

- **ID**: ticket-469
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-29

## Goal and scope

- Fix the `#684` <-> `#685` integration bug in `planfile/acceptance_readback.py`: when a `criterion_acceptance` journal entry is wrapped inside a `planfile.ticket-evidence-event/v1` envelope (`entry["evidence"]` mapping), unwrap `payload = rec["evidence"]` and cross-check outer `idempotency_key` against `payload["nonce"]` (`envelope_nonce_mismatch`).
- Preserve full backward compatibility with flat `criterion_acceptance` records, full outer-envelope secret/host-path/PAN scanning, exact output schema, and all fail-closed invariants (`writes_live_store=false`, `ledger_presence_equals_accepted=false`, `acceptance_granted=false`, `production_gate="HOLD"`).
- Add end-to-end (`evaluate_attestation_acceptance_mapping` -> `Planfile.append_ticket_evidence` -> `read_criterion_acceptances_from_journal`) and envelope fail-closed tests (including non-mapping `evidence`) in `tests/test_acceptance_readback.py`.

## Acceptance criteria

- [x] AC-01: `project_criterion_acceptances()` and `read_criterion_acceptances_from_journal()` unwrap `planfile.ticket-evidence-event/v1` `evidence` mappings cleanly while rejecting `idempotency_key != evidence.nonce`, outer-envelope host path leaks, and malformed non-mapping `evidence` payloads.
- [x] AC-02: End-to-end `tmp_path` test passes from mapping through journal append to cursor readback, and `ruff`, targeted `pytest` (`66 passed in 23.30s`), `./project/governance-check.sh` (`GOV-PASS`), and `wellman check` (`0 error(s)`) pass with zero live `.planfile` mutations.
