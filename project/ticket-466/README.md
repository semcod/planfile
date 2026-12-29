# Ticket 466: Support native Planfile ticket and URG criterion evidence shapes in acceptance mapping

- **ID**: ticket-466
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-29

## Goal and scope

- Keep `evaluate_attestation_acceptance_mapping()` in `planfile/acceptance_mapping.py` strictly backward-compatible, pure, read-only, and fail-closed (`writes_live_store=false`, `grants_execution_authority=false`, `auto_import=false`, `acceptance_granted=false`, `production_gate="HOLD"`).
- Support native on-disk `.planfile` `Ticket` objects that omit top-level `scope` and derive a single unambiguous scope from `sync.github.repository`, `source.context.finding_id`, `source.context.proposal_id`, or `labels` `dedupe:scope:...` entries.
- Support native `wellmanifest.urg/criterion-evidence-record/v1alpha1` evidence files wrapping `evidence_records: [...]`, optional `fixture_files: {...}`, and `repository`, computing a deterministic canonical SHA-256 `evidence_sha256` when absent.
- Add unit tests in `tests/test_acceptance_mapping.py` covering positive native evaluation and fail-closed normalization edge cases.

## Acceptance criteria

- [x] AC-01: Native `.planfile` ticket and `wellmanifest.urg/criterion-evidence-record/v1alpha1` inputs normalize cleanly while flat schemas remain unchanged and invalid/ambiguous/conflicting inputs fail closed.
- [x] AC-02: `ruff` and targeted `pytest` pass locally with zero live `.planfile` or `operations/dockuri.json` mutations (`12 passed in 0.57s`, `GOV-PASS`).
