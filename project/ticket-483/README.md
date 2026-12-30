# Ticket 483: Pin autonomy 64 standalone owner input placeholder contract

- **ID**: ticket-483
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-30

## Goal and scope

Pin `wellmanifest/autonomy` to `6655b4b352ed33dd2aeb5c9bdbb6379b38fbb067`
(`wellmanifest/autonomy#64`, `P0-B`), synchronize
`planfile/autonomous_intake_rules.py` verbatim below `MISSING_SCHEMA = `, and
add 4 regression cases to `tests/fixtures/autonomy_intake_cases.json` so
standalone `"owner input is required"` and `"owner decision is required"`
success criteria yield `needs_input` / `MISSING_SUCCESS_CRITERIA` with
`draftPlanAllowed=false`, while measurable mentions stay admitted.

`SESSION_EXECUTION_AUTHORIZATION`: authorized by the user's explicit
continuation request (`kontynuuj`). Publication proceeds only through the
declared promoted Local Validator (`autonomous-validator-proof`).

## Acceptance criteria

- [x] AC-01: `AUTONOMY_CONTRACT_REVISION` points to `6655b4b352ed33dd2aeb5c9bdbb6379b38fbb067` and `planfile/autonomous_intake_rules.py` matches `autonomy@6655b4b3` verbatim below `MISSING_SCHEMA = `.
- [x] AC-02: `tests/fixtures/autonomy_intake_cases.json` includes `contractRevision`, updated `rulesSha256`, and the 4 `P0-B` regression cases with exact `expected` outputs from `autonomy@6655b4b3`.
- [x] AC-03: `pytest tests/test_autonomous_ticket_intake.py tests/test_autonomous_admission_gate.py`, `./project/governance-check.sh`, `wellman check`, and GitHub Actions pass.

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
