# Ticket 504: Require the completion receipt on every HTTP path that closes a governed ticket

- **ID**: ticket-504
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

A ticket under `process-envelope:v2` could be closed without its completion receipt through `PATCH`, `update-if-current`, `/dsl`, `/query` and the assistant action, although `/done` and `/complete` refuse it. All of them now apply the rule of `/complete`, including status aliases such as `closed`. Found in the Atlas r6.89 criteria review (ticket-503).

## Acceptance criteria

- [ ] AC-01: Scope is approved by a human owner.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 56/100 |
| Complexity | L |
| Estimated effort | 61 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
