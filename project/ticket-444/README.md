# Ticket 444: Fix undefined planfile name in cli_loader and yaml_loader

- **ID**: ticket-444
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-26

## Goal and scope

Fix 4 `F821` undefined-name `NameError` bugs from an incomplete rename of `planfile` -> `strategy`:
- `planfile/loaders/cli_loader.py:64`: `planfile.model_dump()` -> `strategy.model_dump()`
- `planfile/loaders/yaml_loader.py:235-237`: `planfile.tasks` -> `strategy.tasks`

`SESSION_EXECUTION_AUTHORIZATION`: Autonomous continuation (`"kontynuuj"`) performing verified `F821` bug fixes in `semcod/planfile`. Protected publication only.

## Acceptance criteria

- [x] AC-01: `ruff check --select E9,F821 planfile/loaders/cli_loader.py planfile/loaders/yaml_loader.py` passes with 0 errors.
- [x] AC-02: `python3 -m py_compile`, loader smoke/pytest checks, and `./project/governance-check.sh --no-cache` / `--actor ci` pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 48/100 |
| Complexity | M |
| Estimated effort | 47 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
