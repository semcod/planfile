# Ticket 481: Pin the autonomy contract that requires consent

- **ID**: ticket-481
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-30

## Goal and scope

Autonomy #62 (`7858d88`) holds a ticket that names no consent to execute. Planfile
still admitted it. Pin the new revision and copy its rules (#694).

## Acceptance criteria

- [x] AC-01: Claim and start refuse a ticket without consent or without a `grantId`.
- [x] AC-02: A draft plan is allowed when only consent, only scope or both are missing.
- [x] AC-03: All recorded cases give the decision of `7858d88`.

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
| Estimated effort | 60 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
