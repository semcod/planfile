# Ticket 363: Document Planfile agent execution audit and incident evidence

- **ID**: ticket-363
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-12

## Goal and scope

Document the verified Claude incident, the new execution fields, the UriBus
delivery boundary and the conditions for meaningful harness comparisons.
The API implementation is tracked in semcod/planfile ticket-361 and the
first producer in subactor/coding-agent ticket-397.

SESSION_EXECUTION_AUTHORIZATION: the owner requested investigation and
traceability of agent runs, follow-up tickets and UriBus records.

## Acceptance criteria

- [x] AC-01: Link each incident conclusion to independently readable evidence.
- [x] AC-02: Document execution metadata, ticket relations and delivery gaps.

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
