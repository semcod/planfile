# Ticket 344: Avoid scanning all sprints during bounded index repair

- **ID**: ticket-344
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-06

## Goal and scope

Prevent `index_repair.reconcile_index` from iterating `*all_sprints` (100+ historical YAML archives totaling >32 MB `MAX_REPAIR_BYTES`) when resolving deleted or unlocated ticket IDs, by checking `"current"`, `locations`, `changed_sprints`, the committed SQLite `prior_sprints` for affected IDs, and `"backlog"` (when a previously indexed sprint changed).

## Acceptance criteria

- [x] AC-01: `_indexed_sprints_for_ids` looks up committed `(id, sprint)` mappings only for `ids` via the routing index without scanning unrelated archives.
- [x] AC-02: Deleting a ticket or writing orphan evidence no longer reads untouched historical archives or blows `MAX_REPAIR_BYTES` into a full rebuild.
- [x] AC-03: All tests in `tests/test_index_repair.py` and `./project/governance-check.sh` pass cleanly.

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
