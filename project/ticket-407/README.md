# Ticket 407: Ignore ticket ids quoted in prose when seeding the allocator

- **ID**: ticket-407
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-18

## Goal and scope

cotutorial issue #262 (PLF-36514). A description that quoted a ticket of another store raised the
local counter: after ticket 059 quoted central ticket 36507, the next local ticket became 36508.

`tests/test_sharded_yaml_storage.py` joined the scope after allocation: two of its tests relied on
prose ids. No other ticket reserves that file.

SESSION_EXECUTION_AUTHORIZATION: the owner asked for this ticket (2026-12-18).

## Acceptance criteria

- [x] AC-01: A higher foreign id quoted in prose leaves the next id unchanged.
- [x] AC-02: The deduplication marker and the `planfile_id` line still reserve their id.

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
