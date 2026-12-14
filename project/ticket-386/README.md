# Ticket 386: Grant infrastructure workstream ownership of `.dockerignore` and `tests/test_docker_supply_chain.py`

- **ID**: ticket-386
- **Owner**: gemini
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-14

## Goal and scope

Add `".dockerignore"` and `"tests/test_docker_supply_chain.py"` to `coordination.workstreams.infrastructure.ownedPaths` in `.governance/manifest.json` so container build changes under `Dockerfile` (such as `PLF-35533` bundling `packages/planfile-native`) can atomically update `.dockerignore` and its supply-chain tests without cross-workstream rejection (`GOV-WORK-START-001`).

## Acceptance criteria

- [x] AC-01: `.governance/manifest.json` assigns `.dockerignore` and `tests/test_docker_supply_chain.py` to `coordination.workstreams.infrastructure.ownedPaths`.
- [x] AC-02: `.venv/bin/pytest tests/test_docker_supply_chain.py -q`, `./project/governance-check.sh --base origin/main`, and `wellman check --standard wellmanifest/new-project` pass with 0 errors.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
