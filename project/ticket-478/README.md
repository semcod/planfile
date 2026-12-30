# Ticket 478: Adopt the autonomy 57 admission contract

- **ID**: ticket-478
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-30

## Goal and scope

Autonomy #57 (`08d37aa`) changed the ticket admission contract. Planfile still used
`25f7295`, so it admitted revoked consent and `TBD` criteria (#694). Adopt the new
revision without central rollout.

The field rules are now a copy of the Autonomy module in
`planfile/autonomous_intake_rules.py`. Planfile's own gates pass the current time, so
a consent that passed its `expiresAt` also stops claim and start.

## Acceptance criteria

- [x] AC-01: 80 pinned cases give the decision, reasons and `draftPlanAllowed` of `08d37aa`.
- [x] AC-02: Claim and start stay refused when only the scope is missing.
- [x] AC-03: The parity tests use the pinned revision, not the state of a sibling checkout.
- [ ] AC-04: The effect on the held central tickets is measured before a central rollout (separate work).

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
| Estimated effort | 63 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
