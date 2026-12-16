# Ticket 397: Expose revision-bound GitHub publication status for one Planfile ticket

- **ID**: ticket-397
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-16

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under CoTutorial PLF-024 / #184 and semcod/planfile#202. Expose read-only publication evidence for one ticket and the current outbound payload. Reuse the retry journal and verified receipts. Preserve existing create and publication behavior.

## Acceptance criteria

- [x] AC-01: Return a GitHub URL only for a receipt matching the selected ticket, repository, and outbound revision. Report queue and failure evidence without performing writes.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 68/100 |
| Complexity | L |
| Estimated effort | 64 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
