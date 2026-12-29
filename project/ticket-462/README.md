# Ticket 462: Add read-only DockURI operations manifest for Planfile proposal reconcile

- **ID**: ticket-462
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-29

## Goal and scope

`SESSION_EXECUTION_AUTHORIZATION`: User requested continuation from Atlas
r6.49 (`readback/registry-gaps.json`: `GAP-REG-PROPOSALS-003`,
`GAP-REG-COMPARE-004`, `GAP-REG-BUNDLE-007`, `GAP-REG-SOURCE-DIFF-006`,
`integration` workstream).

Scope (repo-relative):
- `operations/dockuri.json`: closed read-only DockURI manifest (`wellmanifest.dockuri/manifest/v1`, `catalog_only_no_execution_grant`, `grants_execution_authority: false`) declaring 5 pure/read operations bound to existing callables in `planfile/proposal_reconcile.py` (no CAS write mutation).
- `operations/test_dockuri_manifest.py`: Python 3.10+ strict JSON, secret-free, schema/authority, `synthetic_fixture_only`, and live `runtimeRef` callable tests.

## Acceptance criteria

- [x] AC-01: `operations/dockuri.json` declares 5 unique `proc://semcod-planfile/.../v1` pure/read operations with closed schemas and `grants_execution_authority: false`.
- [x] AC-02: `build_change_materials` keeps `synthetic_fixture_only: true` and `create_return_package` keeps `authority: false`, `auto_import: false`, `production_gate: "HOLD"`.
- [x] AC-03: Every `runtimeRef` resolves to a live callable in `planfile/proposal_reconcile.py`.
- [x] AC-04: `pytest`, `./project/governance-check.sh`, and `wellman check` pass.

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
| Estimated effort | 47 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
