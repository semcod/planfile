# Ticket 423: Expose cross-store-readiness CLI command

- **ID**: ticket-423
- **Owner**: antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-22
- **Related Planfile**: `semcod/planfile:PLF-29322`, `semcod/planfile:PLF-29433`

## Goal and scope

Expose `evaluate_cross_store_graph` cleanly on both `planfile cross-store-readiness`
and `planfile ticket cross-store-readiness`, supporting `--edges-file`,
`--workspace-root`, `--format table|json|yaml`, and `--fail-on-cycle`.

## Acceptance criteria

- [x] AC-01: Both `planfile cross-store-readiness` and `planfile ticket cross-store-readiness` emit `planfile.cross-store-readiness/v1` in `table`, `json`, or `yaml` without invoking executors.
- [x] AC-02: Invalid/unqualified edge JSON returns exit code `2`; detected cycles return exit code `1` when `--fail-on-cycle` is enabled.
- [x] AC-03: Unit tests in `tests/test_cross_store_dependencies.py` pass alongside `tests/test_executable_queue.py`.
