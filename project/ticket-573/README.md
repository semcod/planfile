# Ticket 573: Normalize ticket update status aliases before workspace sync (PLF-44833)

- **ID**: ticket-573
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-02

## Goal and scope

PLF-44833 covers single and bulk CLI updates. The workspace synchronizer
reads the stored status directly. A completion alias can look correct in
ticket show while blocking synchronization with hold_state. Reuse the
Ticket model's status rules before choosing sync behavior and persisting.

SESSION_EXECUTION_AUTHORIZATION follows the owner's request to continue
the Planfile synchronization repair. Scope is limited to the CLI and its
offline regression tests. Publication requires independent validation.

## Acceptance criteria

- [x] AC-01: Persist canonical status values for single and bulk updates.
- [x] AC-02: Reject invalid statuses before writes and preserve sync choices.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 60/100 |
| Complexity | M |
| Estimated effort | 51 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
