# Ticket 429: Add diff-scoped ruff check to test-locked workflow

- **ID**: ticket-429
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-22

## Goal and scope

Tracks Planfile `PLF-29436`: add a diff-scoped `ruff check --no-cache` step on changed Python files to `.github/workflows/test-locked.yml` (matching `onedev/local-verify`) while keeping the required `test` job name and matrix checks intact.

## Acceptance criteria

- [x] AC-01: `.github/workflows/test-locked.yml` runs diff-scoped `ruff check --no-cache` on changed `.py` files against the validated PR/push base SHA.
- [x] AC-02: Existing workflow YAML, workflow policy tests, `governance-check.sh`, and `wellman check` pass.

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
| Estimated effort | 44 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
