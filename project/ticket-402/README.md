# Ticket 402: Split _process_external_ticket into processing helpers

- **ID**: ticket-402
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the GitEv refactoring program wave C. _process_external_ticket was a 148-line hotspot; deterministic extraction moves generated-ticket lookup and the import/update transition into private helpers.

## Acceptance criteria

- [x] AC-01: _process_external_ticket delegates generated local lookup and import/update transition to private helpers; selection and Try lookup stay unchanged.
- [x] AC-02: Relevant tests, ruff, governance-check and the planfile suite pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
