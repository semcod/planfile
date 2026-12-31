# Ticket 513: Prepare planfile 0.1.137

- **ID**: ticket-513
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

The fixes merged after 0.1.136 are only on `main`. This gives the current code its
own number. The recorded published version becomes 0.1.136.

The owner asked for this pull request on 2026-12-31. Publishing is a separate decision: nothing
is uploaded or tagged here. Installed copies and the central container stay as they are.

## Acceptance criteria

- [x] AC-01: Every version source says 0.1.137, and the dependencies are unchanged.

## Release record

| | |
| --- | --- |
| Closing tickets | #776 and #777: a ticket under a process envelope needs a completion receipt on every HTTP path, and one update cannot remove the envelope |
| Proposal import | #778: a `dedupe:` key with two open tickets is refused |
| GitHub sync | #771, #780 and #782: checked recovery of an uncertain creation, no conflict when both sides were closed, no duplicate marker block |
| Fleet audit | #779 and #783: reads the ticket map in `github.state.yaml` and uses the operational receipt for store identities |
| Source | `main` `a577fac` plus this change of the version |
| Full suite, Python 3.12 | 3135 passed, 27 skipped |
| Trial wheel | all 231 `planfile/` files equal the source |
| 0.1.136 against the tests changed since its release | 65 of 132 fail; none fail on `main` `dedcd70` |

**Before the upload:** Wellman accepts Planfile versions from a fixed list that ends at 0.1.136,
so its export adapters refuse 0.1.137 until it is added in `src/wellman/planfile_adapter.py`.

**Before the central container is upgraded:** the conditions in `subactor/platform#754` apply.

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
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
