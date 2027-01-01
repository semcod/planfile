# Ticket 553: Give CLI tests the same terminal on GitHub and in OneDev

- **ID**: ticket-553
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

CLI tests printed colored, wrapped text on GitHub and plain text in OneDev. semcod/planfile#837 passed in OneDev and failed on GitHub, so it needed another commit and another round of all checks.

## Acceptance criteria

- [x] AC-01: Typer uses the same plain terminal when GITHUB_ACTIONS, FORCE_COLOR or PY_COLORS is set.
- [x] AC-02: The first version of the test from #837 passes with GITHUB_ACTIONS set.
- [x] AC-03: The existing protection of the real Planfile store is unchanged.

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
