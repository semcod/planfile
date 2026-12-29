# Ticket 474: Atlas r6.69 F1-F4 and install drift readback

- **ID**: ticket-474
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-29

## Goal and scope

Record the r6.69 follow-up: F1/F2 results, exact installed versions with an
upgrade and rollback proposal (F3), the schema/checker comparison (F4), and a
list of disk space candidates. Documentation only: nothing is deployed or deleted.

## Acceptance criteria

- [x] AC-01: Versions and digests of source and installations are recorded.
- [x] AC-02: The rollback path is tested on a disposable store and its loss is stated.
- [x] AC-03: Disk candidates exclude OneDev images and data in use.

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
| Estimated effort | 50 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
