# Ticket 401: Pass protected import lint for Planfile harness tickets

- **ID**: ticket-401
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

Fix the import block flagged by protected OneDev job `f1bd46a6fb8dda4ca22b51cf` on PR #605. Preserve the harness contract already merged in #605.

## Acceptance criteria

- [ ] AC-01: Ruff import sorting passes for the ticket model.
- [ ] AC-02: Existing harness persistence and HTTP tests pass.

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
