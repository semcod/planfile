# Ticket 558: Stop repeated workspace lookups after a verified terminal skip (PLF-44639)

- **ID**: ticket-558
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

The owner requested a fix for recurring autonomous delivery failures.
PLF-44639 and #833 cover the enrolled workspace adapter and its SQLite
journal after a terminal ticket has been skipped. The incremental sync
engine and the independent project retry queue remain outside this change.
No changes to the live queue, enrollment or timer. Production stays on HOLD.

## Acceptance criteria

- [x] AC-01: Reproduce repeated lookups and bound reuse of a fully verified terminal skip.
- [x] AC-02: Keep retries, active work, pending creates, archived rows, shared bindings and conflicting evidence visible.
- [ ] AC-03: Submit the exact tested change for independent verification and read back the publication decision.

## Behavior

An expired error-only row can be replaced only after the workspace
verifies the repository, finishes a marker search with no match or sign
of an edited issue, receives skip from URIReactor and verifies the local
snapshot again. The journal write compares against its original row.
An intervening recovery or binding wins.

The receipt contains a digest and the time of the successful search.
There is no ticket text in it. The row stays discoverable even in history.
Each pass checks the current route, enrollment, assignment and policy.
The same receipt lasts at most one hour, equal to the maximum retry
interval. Replaying a receipt never extends that deadline. A changed
record, new binding, clock reversal or expired receipt requires fresh
evidence. The next successful observation can replace the prior one.

## Verification

A synthetic replay with nine archived rows among eleven completions,
including four explicit opt-outs, reopened the journal for each pass.
With complete negative search responses the earlier code searched
seven times on each pass. The candidate performed seven searches on
the first pass and zero on each of the next two. The opt-outs were
preserved. These counts describe the fixture only.

The adapter and fairness suites passed 115 cases, including 28 new
regressions. A further 204 tests passed across observation, routing,
completion, retries and synchronization. Testless covered 60 of 60
changed executable lines in the adapter. Ruff checked both Python files.
The recovery CLI fixture has a separate enrollment permission dependency
tracked by PLF-44690. It fails under umask 002 with a group-writable
file and passes under 022. The complete adapter run used 022 with the
original enrollment check enabled. No scope or publication gates changed.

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
