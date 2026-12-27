# Ticket 448: Replay native priority writes with an atomic receipt

- **ID**: ticket-448
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-27

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION covers the operator's request to continue
Scope Atlas r6.13 lane B, specifically the existing native CAS and replay gap.
A committed priority update followed by a lost response currently returns a
stale conflict on retry. Enable an optional, bounded receipt for keyed
priority updates using the existing canonical Planfile write. Keep the
unkeyed conditional route contract and the numeric Taskinity JSON counter.
Scope is the Planfile server and store. PHP integration and target acceptance
remain separate.

## Acceptance criteria

- [x] AC-01: Both YAML layouts store one priority mutation and its receipt
  under the same lock and in the same canonical row.
- [x] AC-02: An exact replay returns the original receipt after reopening
  the store. A stale token for a new key and changed input for an existing key
  return distinct conflicts without a second effect.
- [x] AC-03: Keyed requests accept only priority updates. Preserve unkeyed
  responses, concurrent CAS, receipt privacy and the documented replay window.

## Replay contract

The existing conditional update route keeps its ticket response for unkeyed
requests. A keyed request requires a priority, the expected native revision,
an actor and a reason. Its response carries the original native revision and
whether the receipt was replayed. Keep the last 50 keyed priority receipts per
ticket against process restart and later ordinary updates. A receipt is not a
cursor for the evidence journal.

The regression suite exercises both YAML layouts, failure before persistence,
two concurrent attempts, actor isolation and the existing process-envelope
validation. All mutations in verification used generated tickets.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 60/100 |
| Complexity | L |
| Estimated effort | 64 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
