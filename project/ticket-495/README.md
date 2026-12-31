# Ticket 495: Prepare planfile 0.1.136

- **ID**: ticket-495
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

0.1.135 reached PyPI minutes before #734 was merged, so it has no `planfile sync fleet-audit`.
This gives the current code its own number. The recorded published version becomes 0.1.135.

The owner approved publishing this version on 2026-12-31. The upload and the tag follow after
the merge, from the merge commit. Installed copies and the central container stay as they are.

## Acceptance criteria

- [x] AC-01: Every version source says 0.1.136, and the dependencies are unchanged.

## Release record

| | |
| --- | --- |
| Changes since 0.1.135 | #734 adds `sync fleet-audit`, fleet eligibility and discovery fixes, and deferred counts; #765 keeps `fleet-audit` running past unreadable directories |
| Source | `main` `7e18511` plus this change of the version |

Wellman accepts Planfile versions from a fixed list that ends at 0.1.134, so its export
adapters refuse 0.1.135 and 0.1.136 until they are qualified there.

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
| Estimated effort | 56 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
