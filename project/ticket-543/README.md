# Ticket 543: Keep autonomous CLI paths consistent with the accepted ticket scope

- **ID**: ticket-543
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

Seeded read-only from Planfile ticket `PLF-44630` (https://github.com/semcod/planfile/issues/830).

## Acceptance criteria

- [x] AC-01: Reproduce both cases using synthetic tickets. With an explicit, valid scope.allowedPaths list and no --files arguments, store each declared path once. Make the preview agree with the stored ticket. Repeated --files arguments with the same scope must work.
- [x] AC-02: Reject ambiguous or inconsistent explicit paths before any write, dedupe mutation or sync. Give an actionable hint to pass one --files argument per path. Preserve literal commas in an individually declared filename, exact case, normal non-autonomous behavior and the existing intake validation contract.
- [ ] AC-03: Cover empty, malformed, conflicting and repeated input, complete consent and the integration selection in offline tests. Do not edit existing tickets, change sync policy, deploy or publish releases. Run the repository gates and request independent review.

## Validation

The CLI derives the file list from the declared paths before preview or
store discovery. It preserves the consent document, treats commas as
filename characters and rejects mismatched explicit options before any
synchronization. Each path is kept once in its declared order.

The synthetic CLI cases reproduced 34 failures on the preceding revision.
All 414 tests in the wider selection now pass with 83 warnings, including
SQLite resource warnings. All 19 new executable statements ran. Ruff passed.
An offline check passed actual CLI output to the allocator input reader.
It recovered all four names with omitted or repeated file options and
rejected a combined option before any write or sync. No existing tickets,
runtime pins or release configuration were changed by the implementation.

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
