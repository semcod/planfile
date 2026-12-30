# Ticket 490: Prepare planfile 0.1.134 release metadata

- **ID**: ticket-490
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-30

## Goal and scope

0.1.133 is on PyPI without the fix for the admission gate (#710, #711). This gives the
current code its own number. The recorded published version becomes 0.1.133.

Preparation only: no upload, no tag and no installation. The owner decides about publishing.

## Acceptance criteria

- [x] AC-01: Every version source says 0.1.134, and the dependencies are unchanged.

## Release record

| | |
| --- | --- |
| Changes since 0.1.133 | #711 keeps the gate for a ticket that lost its document; #706 restart on a Python without `pidfd_send_signal`; #707 no fixed home path in the TestQL defaults |
| Source | `main` `7682e05` plus this change of the version |
| Full suite | 3023 passed, 22 skipped, 0 failed on Python 3.12 |

Open before publishing or installing:

- The final wheel must be built from the merge commit and checked together with Wellman.
- The central upgrade stays on hold; its conditions are in the transition plan of subactor/coding-agent.
- After a return, `GET` can hide a document that is in the ticket file (#710).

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
| Estimated effort | 64 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
