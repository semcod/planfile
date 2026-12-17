# Ticket 400: Record planned harness on Planfile tickets

- **ID**: ticket-400
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

Record the planned harness separately from the actor and from the runtime observed during a run. Accept a harness identifier through SDK, CLI and HTTP ticket operations. Preserve old records without inferring which program ran.

## Acceptance criteria

- [ ] AC-01: New tickets persist a validated harness identifier. Tickets without an assignment expose `unassigned`, including legacy reads.
- [ ] AC-02: CLI and HTTP can explicitly change a ticket harness. Other updates and historical run events preserve their original meaning.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 60/100 |
| Complexity | L |
| Estimated effort | 67 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
