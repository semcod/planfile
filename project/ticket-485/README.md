# Ticket 485: Add Linux ctypes fallback and clear error for missing signal.pidfd_send_signal

- **ID**: ticket-485
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-30
- **Authorization**: SESSION_EXECUTION_AUTHORIZATION (autonomous continuation request to resolve the open second criterion of `semcod/planfile#702` without modifying central queues, installed wheels, foreign worktrees, or bypassing protected review/merge boundaries).

## Goal and scope

Fix the second criterion of `semcod/planfile#702`: on Linux Python builds that omit `signal.pidfd_send_signal` (such as `uv`'s Python 3.12 build), `planfile/cli/groups/serve/local.py` previously raised `AttributeError` and surfaced it as an `"unverified service"` error. Add a Linux `ctypes` fallback (`libc.pidfd_send_signal`, then `libc.syscall(424, ...)`) that preserves exact pidfd PID-reuse protection (never falling back to unpinned `os.kill`), and raise a clear `RestartError` naming `pidfd_send_signal` when neither stdlib nor libc/kernel support is available.

## Acceptance criteria

- [x] AC-01: Replacing a recorded local server succeeds on Linux Python builds lacking `signal.pidfd_send_signal` while preserving pidfd PID-reuse protection (no unpinned `os.kill`).
- [x] AC-02: When neither `signal.pidfd_send_signal` nor libc/kernel `pidfd_send_signal` is available (or `ENOSYS` is returned), `serve_endpoint` refuses with a clear `RestartError` mentioning `pidfd_send_signal` instead of `"unverified service"`.
- [x] AC-03: `tests/test_serve_restart.py` passes on `.venv/bin/python` and real replacement is verified under `uv` Python `3.12.13` (where `os.pidfd_open` and `signal.pidfd_send_signal` are both absent).
- [ ] AC-04: Governance check, `wellman check`, hygiene scan, and PR checks pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
