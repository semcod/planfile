# Ticket 439: Guard new ticket evidence with the observed revision (tc-03)

- **ID**: ticket-439
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-26

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION covers the operator's request to implement and
supervise Reactor project continuity. Scope r6.4 tc-03, r64-contract-receipt,
requires a receipt to apply to the observed revision of the ticket. An
idempotency key alone cannot detect an intervening change before a first write.

Add an optional revision precondition to the Planfile and Store SDK methods.
Use isolated fixtures and protected publication. This ticket grants no server
or deployment changes, imports, live queue writes or ticket transitions.

## Acceptance criteria

- [x] AC-01: Refuse stale new evidence under the mutation lock without writing a receipt.
- [x] AC-02: An exact replay after a lost response writes nothing. Reject conflicting payloads and mismatched embedded keys.
- [x] AC-03: Current projected revisions and callers omitting the precondition work on both YAML layouts.

The SDK takes the observed ticket's `updated_at.isoformat()` as the optional
`expected_updated_at`. Store the criterion identifier and revision in the
receipt payload so that reusing its key with a changed criterion fails.
The caller remains responsible for verifying criterion identity and authority.
An evidence append leaves status unchanged.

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
| Estimated effort | 54 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
