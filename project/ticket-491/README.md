# Ticket 491: Adopt wellmanifest/new-project 0.20.190

- **ID**: ticket-491
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-30

## Goal and scope

Adopt the published standard release 0.20.190 (`adad41a1`) with its official updater. Its only new change is wellmanifest/new-project#866: the pytest governance gate judges a pull request by the base that GitHub merged into it, so files of other pull requests no longer cause `GOV-SCOPE-001`. The owner agreed on 2026-12-30.

## Acceptance criteria

- [x] AC-01: Only the five files of the published upgrade plan change, the updater reports no drift, and the governance check passes.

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
| Planning budget | 120 min |
| Split recommended | no |

Diagnostics: RADAR-ACCEPTANCE-MISSING.
<!-- ticket-radar:end -->
