# Ticket 465: Register `evaluate_attestation_acceptance_mapping` in `operations/dockuri.json`

- **ID**: ticket-465
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-29

## Goal and scope

- Registered `evaluate_attestation_acceptance_mapping` as the 6th catalog-only `pure` operation in `operations/dockuri.json` (`proc://semcod-planfile/evaluate-attestation-acceptance-mapping/v1`, `runtimeRef: "planfile/acceptance_mapping.py:evaluate_attestation_acceptance_mapping"`, `writes_live_store: false`, `acceptance_granted: false`, `production_gate: "HOLD"`).
- Updated `operations/test_dockuri_manifest.py` to expect 6 operations, allow `planfile/acceptance_mapping.py`, assert closed output schema invariants, and run a live `READY_FOR_OWNER_AUTHORIZATION` smoke test.

## Acceptance criteria

- [x] AC-01: `ruff` and targeted `pytest` pass locally.
