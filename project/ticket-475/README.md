# Ticket 475: Prepare planfile 0.1.133 release metadata

- **ID**: ticket-475
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-29

## Goal and scope

The number 0.1.132 is on PyPI and in the central container, but `main` has different code under the same number. This proposal gives the current code its own number. It adds the admission check for autonomous tickets (#688, #690), the acceptance readback (#681 to #687) and the read-only proposal reconcile (#677 to #680). The recorded published version changes from 0.1.131 to 0.1.132, which PyPI serves since 2026-12-27.

Preparation only: no upload, no tag and no installation. The owner decides about publishing.

## Acceptance criteria

- [x] AC-01: Every version source says 0.1.133, and the dependencies are unchanged.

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
