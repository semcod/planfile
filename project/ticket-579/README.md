# Ticket 579: Handle empty ticket exports and DevOS JSON intake reports

- **ID**: ticket-579
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-02

## Goal and scope

Support the DevOS D53 invocation of ticket intake-report and read empty Planfile exports correctly (Atlas r6.117 VP-03, follow-up to #867). SESSION_EXECUTION_AUTHORIZATION covers the requested DevOS dependency work. Scope is limited to the CLI and its tests.

## Acceptance criteria

- [x] AC-01: Empty lists are accepted and an explicit tickets field takes precedence over items.
- [x] AC-02: Invalid input and unsupported formats stop before draft creation.
- [x] AC-03: DevOS --format json and --json produce identical reports with queue filtering and no grant.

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
| Estimated effort | 51 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
