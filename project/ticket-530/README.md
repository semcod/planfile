# Ticket 530: Prepare planfile 0.1.138

- **ID**: ticket-530
- **Owner**: agent:claude-code
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

The fixes merged after 0.1.137 are only on `main`, among them the workspace issue checks
(PLF-44520, PLF-44550, PLF-44523), the protection of workspace tracking issues (PLF-44537) and
descriptions that only repeat their own identity marker (PLF-44551). This gives that code its own version.
Only version sources change; the dependencies are the same.

The owner approved publishing 0.1.138 on PyPI and installing it on this computer on 2027-01-01.

## Acceptance criteria

- [x] AC-01: Every version source states 0.1.138 and the full suite passes.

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
