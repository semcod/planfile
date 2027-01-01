# Ticket 564: Report ready tickets that the admission gate refuses

- **ID**: ticket-564
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

A command shows which ready tickets the admission gate would refuse and drafts their intake documents, so that the owner can decide before the central API is upgraded.

## Acceptance criteria

- [x] AC-01: planfile ticket intake-report lists the open ready tickets that the gate refuses, with the missing fields of each, from a store or from an exported JSON file, and changes no ticket.
- [x] AC-02: The report groups the tickets by whether their text contains criteria and paths.
- [x] AC-03: With --drafts DIR it writes one private draft per ticket outside the store; values that are missing, contradictory or only mentioned in prose stay missing, and existing drafts are kept.
- [x] AC-04: A draft never contains a valid consent.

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
| Estimated effort | 57 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
