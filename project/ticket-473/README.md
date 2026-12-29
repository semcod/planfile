# Ticket 473: Refuse claim and start of held autonomous tickets

- **ID**: ticket-473
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-29

## Goal and scope

Autonomy section 8.1 requires admission before task selection or a queue state
transition. Until now only the queue filter checked it, so a held autonomous
coding ticket could still be claimed or started directly (finding F1). The CLI
and API also accepted intake JSON with duplicate keys or `NaN`, which the
canonical Autonomy loader rejects (finding F2).

- F1: the store refuses an update that moves a ticket into execution or gives
  it a new lease while its intake is not admitted. A claim without a lease is
  checked in the claim path. SDK, CLI and API share this gate; the API answers
  409 with the reason code. `PLANFILE_NO_AUTONOMY_FILTER` does not open it.
- F2: intake JSON is parsed strictly in the CLI and in API create and update.
  The checker itself rejects non-finite numbers.
- Unchanged: tickets that are not autonomous coding, including human tickets,
  and updates that do not start execution.

Out of scope: deployment to the central container, and the difference between
the Autonomy JSON Schema and its checker (finding F4).

## Acceptance criteria

- [x] AC-01: Claim and start of a held ticket are refused through SDK, CLI and
  API, with no change to the ticket and no claim receipt.
- [x] AC-02: The same ticket can be claimed or started after its intake is corrected.
- [x] AC-03: Duplicate keys and non-finite numbers are refused before any write.
- [x] AC-04: Human and other tickets are unaffected.

Evidence: `tests/test_autonomous_admission_gate.py`.

## Rollout note

A read-only count of the central store on 2026-12-29 found 587 open autonomous
tickets out of 1620 active ones without an admitted intake. They will be refused
once this version runs there, until their intake is completed.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 68/100 |
| Complexity | L |
| Estimated effort | 73 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
