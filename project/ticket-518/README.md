# Ticket 518: Warn when Wellman does not list the prepared Planfile version

- **ID**: ticket-518
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

Wellman accepts only the Planfile versions it lists. Twice a new version was
merged before anyone saw the refusal (#713, PLF-44162). Report it while the
release is prepared, in `python -m planfile.ci_readiness`.

## Acceptance criteria

- [x] AC-01: The check warns when the current Wellman does not list the version.
- [x] AC-02: The warning names the version and the Wellman file to change.
- [x] AC-03: The list stays strict; the warning does not change any verdict.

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
