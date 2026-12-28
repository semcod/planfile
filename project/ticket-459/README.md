# Ticket 459: Upgrade wellmanifest/new-project to 0.20.187

- **ID**: ticket-459
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-28

## Goal and scope

Adopt the immutable wellmanifest/new-project 0.20.187 package and preserve the
bounded repair delta required for the existing PR to pass the repository test
gate when the trusted runner places pytest temp directories inside the checkout.

The repair isolates Git repository discovery from enclosing checkouts during
cross-store origin lookup and keeps pytest temporary directories from inheriting
the enclosing repository boundary. Governance ownership and the ticket scope
record the exact repair path.

## Acceptance criteria

- [x] AC-01: Adopt the complete immutable wellmanifest/new-project 0.20.187 package with its integrity lock.
- [x] AC-02: Cross-store origin lookup does not inherit an enclosing repository when a nested path is not a valid Git repository.
- [x] AC-03: Focused CLI startup, cross-store projection and health-check tests pass with pytest temp directories inside the checkout.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 72/100 |
| Complexity | L |
| Estimated effort | 195 min |
| Planning budget | 120 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
