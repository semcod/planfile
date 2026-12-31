# Ticket 505: Refuse generic HTTP updates that release a ticket from its process envelope

- **ID**: ticket-505
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

One HTTP update could remove both the `process-envelope:v2` label and the process manifest; the next one could then close the ticket without a completion receipt. Generic updates (`PATCH`, `update-if-current`, `/dsl`, `/query`) now refuse a result that is no longer under the envelope (409 `process_envelope_removal_refused`). Correcting the manifest and canceling the ticket still work. Approved by the owner after ticket-504.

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
| Impact score | 64/100 |
| Complexity | L |
| Estimated effort | 66 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
