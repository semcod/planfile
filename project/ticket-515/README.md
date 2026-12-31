# Ticket 515: Read planfiles faster in the fleet audit

- **ID**: ticket-515
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

The owner's fleet audit stopped after 35 seconds. 98% of its time went to the
pure Python YAML parser: in 65 seconds it read 107 of 1,098 stores. The audit now
uses the parser written in C that `planfile.core.fastio` already selects, and it
takes file types from the directory listing instead of asking for each file.

The report does not change. This does not promise a full audit below 35 seconds
on a busy computer; the limit of 50,000 directories also stays.

## Acceptance criteria

- [x] AC-01: The audit uses the fast loader and does not examine plain files one by one.
- [x] AC-02: The report is identical to the previous one on two real folders (92 stores).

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
