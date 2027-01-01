# Ticket 522: Make the ticket list source filter match the source tool

- **ID**: ticket-522
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

`planfile ticket list --source TOOL` always returned an empty list. The filter
compared the whole source record of a ticket with the tool name.

## Acceptance criteria

- [x] AC-01: The option returns exactly the tickets of the named tool.

## Authorization

`SESSION_EXECUTION_AUTHORIZATION`: the owner asked on 2027-01-01 to carry out
overdue tasks for the projects and their dependencies. The defect was found
while fixing duplicate tickets in semcod/wup (PLF-17535).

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
