# Ticket 389: Isolate `/ready` and `/readyz` from default threadpool and short-circuit on rebuild lock

- **ID**: ticket-389
- **Owner**: gemini
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-14

## Goal and scope

Prevent `/ready` and `/readyz` health probes from queueing behind saturated default-threadpool `/tickets` scans or blocking on SQLite when `.rebuild.lock` is held:
1. Run `ready()` and `readyz()` via a dedicated `_READINESS_EXECUTOR` (`ThreadPoolExecutor(max_workers=2)`).
2. Check non-blocking `flock()` on `.rebuild.lock` first in `evaluate_deep_readiness()` and short-circuit immediately with HTTP `503` (`reason="ticket_index_rebuilding"`) without querying SQLite `is_current()`.

## Acceptance criteria

- [x] AC-01: Holding `.rebuild.lock` short-circuits `evaluate_deep_readiness()` / `GET /ready` to `503` (`reason="ticket_index_rebuilding"`, `rebuild_lock_busy=True`, `ticket_index_current=False`) without touching SQLite.
- [x] AC-02: `/ready` and `/readyz` execute via `_READINESS_EXECUTOR` and pass `.venv/bin/pytest tests/test_api_read_only_standby.py -q`, `./project/governance-check.sh --base origin/main`, and `wellman check --standard wellmanifest/new-project`.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
