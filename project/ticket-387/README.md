# Ticket 387: Bundle `planfile-native` Rust storage kernel in `Dockerfile` (PLF-35533)

- **ID**: ticket-387
- **Owner**: gemini
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-14

## Goal and scope

Add a digest-pinned Debian Bookworm Rust builder stage (`native-builder`) in `Dockerfile`, allowlist `packages/planfile-native/` sources in `.dockerignore`, and install the compiled `planfile_native` abi3 extension wheel into `/app/.venv` without weakening frozen `uv sync` supply-chain guarantees (`PLF-35533`).

## Acceptance criteria

- [x] AC-01: `docker build` succeeds cleanly and the runtime container loads `planfile_native.AVAILABLE is True` and `planfile.core.native.enabled() is True`.
- [x] AC-02: `.venv/bin/pytest tests/test_docker_supply_chain.py tests/test_native_integration.py -q`, `./project/governance-check.sh --base origin/main`, and `wellman check --standard wellmanifest/new-project` pass with 0 errors.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
