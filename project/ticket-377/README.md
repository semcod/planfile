# Ticket 377: Align the freshness checker pin with Goal 2.2.11 (GITHUB-745)

- **ID**: ticket-377
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-13

## Goal and scope

Move the freshness workflow's exact Goal checker pin to 2.2.11 so it matches the merged automation range and lock, completing the Planfile dependency/CI move.

## Acceptance criteria

- [x] AC-01: `.github/workflows/internal-dependency-freshness.yml` installs `goal==2.2.11`; the workflow remains valid YAML.
- [x] AC-02: The workflow pin agrees with `pyproject.toml`/`uv.lock` and the freshness command is unchanged.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 56/100 |
| Complexity | M |
| Estimated effort | 44 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
