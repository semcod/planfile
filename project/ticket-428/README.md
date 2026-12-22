# Ticket 428: Remove unused ruff F401 imports in store.py and test_next_ticket_autonomy_filter.py

- **ID**: ticket-428
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-22

## Goal and scope

Remove the two unused `ruff F401` imports present on `main` (`bbc6444`) in `planfile/core/store.py` (`record_highwater`) and `tests/test_next_ticket_autonomy_filter.py` (`pytest`) that break OneDev's diff-scoped `ruff check --no-cache` verification (`onedev/local-verify`) on PRs touching those files.

## Acceptance criteria

- [x] AC-01: `ruff check --no-cache planfile/core/store.py tests/test_next_ticket_autonomy_filter.py` passes with zero diagnostics.
- [x] AC-02: Targeted `pytest`, `./project/governance-check.sh`, and `wellman check` pass inside the `ticket-428` worktree.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 52/100 |
| Complexity | M |
| Estimated effort | 51 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
