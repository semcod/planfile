# Ticket 529: Keep tickets that tests create out of the real Planfile store

- **ID**: ticket-529
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

On 2026-12-30 a test run wrote 16 tickets into the store of this repository. The
sync published them as issues #700, #701 and #737-#750.

Planfile looks for a store up to the Git root. Tests found the real store when their
temporary folder was inside the checkout: `tmp_path` with a custom `--basetemp`, and
`tempfile` also under `wellman run`, which sets `TMPDIR` there. A session fixture now
stops Git discovery at the temporary folders. Product code does not change, and the
published issues stay open.

## Acceptance criteria

- [x] AC-01: A test run with its temporary folder inside a checkout leaves the store of that checkout unchanged.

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
