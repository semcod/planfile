# Ticket 532: Accept the read-back of an issue after a repeated own identity was removed

- **ID**: ticket-532
- **Owner**: agent:claude-code
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Planfile 0.1.138 removes a repeated own identity from the managed section (ticket-523), but the check
after the write still compared with the local text that holds the marker, so the export ended with
`sync_readback_description_mismatch` although the issue was correct.

## Acceptance criteria

- [x] AC-01: Such an export succeeds and can be repeated; another identity or text is still refused.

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
