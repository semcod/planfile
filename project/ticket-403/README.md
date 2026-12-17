# Ticket 403: Split sync consistency checks into helpers

- **ID**: ticket-403
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the GitEv refactoring program wave C. check_sync_consistency is a 137-line hotspot; deterministic extraction moves ticket mapping and orphaned state mapping checks into private helpers.

## Acceptance criteria

- [x] AC-01: check_sync_consistency delegates mapping checks to two private helpers while preserving discrepancy order and behavior.
- [x] AC-02: Sync-focused tests, ruff and governance-check pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
