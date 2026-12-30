# Ticket 486: Remove hardcoded host home path from TestQL defaults

- **ID**: ticket-486
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-30
- **Authorization**: SESSION_EXECUTION_AUTHORIZATION (autonomous continuation request to remove the two hardcoded developer home paths flagged in Atlas r6.82 F3 pre-distribution portability audit without modifying central queues, installed wheels, foreign worktrees, or bypassing protected review/merge boundaries).

## Goal and scope

Replace the hardcoded TestQL fallback repository path in `planfile/testql_integration.py` and `planfile/cli/groups/validate/commands.py` with `None` defaulting to the optional `TESTQL_REPO_PATH` environment variable (or `--testql-repo-path`), and add regression tests in `tests/test_testql_integration.py`.

## Acceptance criteria

- [x] AC-01: Neither `planfile/testql_integration.py` nor `planfile/cli/groups/validate/commands.py` contains a hardcoded `/home/` path.
- [x] AC-02: `_resolve_testql_executable` returns `testql_bin` when `TESTQL_REPO_PATH` is unset and resolves `<TESTQL_REPO_PATH>/.venv/bin/testql` when set.
- [ ] AC-03: `ruff check`, `pytest tests/test_testql_integration.py`, `git grep` portability check, governance check, `wellman check`, hygiene scan, and protected Validator merge pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
