# Ticket 376: Align the locked Goal dependency with released 2.2.11 (GITHUB-745)

- **ID**: ticket-376
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-13

## Goal and scope

Align the Planfile automation dependency with the released Goal 2.2.11. The
`pyproject.toml` range and the locked `uv.lock` resolution move together; the
freshness workflow's exact checker pin is a separate infrastructure change.

## Acceptance criteria

- [x] AC-01: `pyproject.toml` requires `goal>=2.2.11` and `uv.lock` resolves
  Goal 2.2.11 with the published artifact hashes.
- [x] AC-02: `uv lock --check` passes and the locked environment installs the
  declared Goal version; no unrelated dependency drift is introduced.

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
