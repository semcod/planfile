# Ticket 508: Verify the prior workspace projection before observing simultaneous terminal agreement

- **ID**: ticket-508
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the owner's request to repair
autonomous delivery in the packages that own it and request independent
publication. Two workspace tickets and their managed issues reached matching
terminal states between observations. Both issue payloads still matched the
original generated content. A third simultaneous edit changed issue text.

Provide the optional URIReactor policy with evidence for the matching cases.
Preserve the policy decision boundary, journal retry times, original source
records, existing grants and all deployment gates.

## Acceptance criteria

- [x] AC-01: Verify the previous open projection, binding, priority and
  terminal pair before supplying evidence. Withhold it on edits or drift.
- [x] AC-02: Confirm a matching observation and replay require no provider
  or ticket writes, including when a previous error is due for retry.
- [x] AC-03: Retain the previous conflict behavior for policies without the
  optional field. Exercise both policies and the existing workspace tests.

## Local verification

The workspace suite passed 45 tests with the previous policy and 45
with the extended policy. The 12 allocator tests also passed. In a paired
offline replay, both unchanged closures qualified and one edited issue
remained held. All 36 mutations lost their evidence. No live journal,
ticket or issue was updated. Deployment remains separately controlled.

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
