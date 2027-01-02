# Ticket 568: Keep the three workspace GitHub transport tests independent of pytest directory names

- **ID**: ticket-568
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-02

## Goal and scope

Seeded read-only from Planfile ticket `PLF-44712` (https://github.com/semcod/planfile/issues/863).

## Acceptance criteria

- [x] AC-01: Change only tests/test_workspace_github.py after the independent umask ticket has settled. Scope the mock to the transport boundary so Git discovery and unrelated subprocess callers are unaffected. Make no real provider requests.
- [x] AC-02: Run both rate-limit cases and the ordinary 403 case with real Git discovery beneath an arbitrary local --basetemp and under the default pytest naming convention. Preserve the retry-after and reset assertions, hard error classification and response redaction.
- [x] AC-03: Repeat the complete workspace tests with the existing URIReactor policy. Keep the product code, CI settings, path discovery and permissions unchanged. Request independent review of the exact result.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 56/100 |
| Complexity | M |
| Estimated effort | 44 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
