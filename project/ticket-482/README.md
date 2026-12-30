# Ticket 482: Let the server restart test wait for a slow first answer

- **ID**: ticket-482
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-30

## Goal and scope

Fix the first part of #702. The test gave the server 0.5 s for one answer, but building the
API schema alone takes 0.71 s of CPU time on Python 3.13 with FastAPI 0.143. No product code
changes; the missing `signal.pidfd_send_signal` stays open in #702.

## Acceptance criteria

- [x] AC-01: The test accepts a slow first answer.
- [x] AC-02: The test still fails when the server does not answer or exits.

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
| Estimated effort | 44 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
