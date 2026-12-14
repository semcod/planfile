# Ticket 388: Track PLF-34929 planfile discovery recurrence analysis doc (`PLF-35534`)

- **ID**: ticket-388
- **Owner**: gemini
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-14

## Goal and scope

Move the untracked `docs/analysis/PLF-34929-planfile-discovery-recurrence-2026-12-13.md` incident analysis out of the primary `main` checkout (`PLF-35534`, eliminating `GOV-TICKET-001` during `pytest`), track it cleanly in Git under `docs/analysis/`, and index it in `docs/README.md`.

## Acceptance criteria

- [x] AC-01: Primary `semcod/planfile` checkout `git status --short` is clean and `.venv/bin/pytest tests/test_api_read_only_standby.py -q` passes directly on `main` without `GOV-TICKET-001`.
- [x] AC-02: `docs/analysis/PLF-34929-planfile-discovery-recurrence-2026-12-13.md` is tracked and indexed in `docs/README.md`, with `./project/governance-check.sh --base origin/main` (`GOV-PASS`) and `wellman check --standard wellmanifest/new-project` passing with 0 errors.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
