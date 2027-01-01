# Ticket 535: Add replace flag for ticket update autonomous intake

- **ID**: ticket-535
- **Planfile**: PLF-44587
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

`planfile ticket update --autonomous-intake` always merges the supplied JSON into
`inputs.autonomous_intake`, so legacy or invalid top-level keys (such as stray
`executor`, `operation`, or typos) persist and keep failing admission with
`UNKNOWN_FIELD`.

Existing callers (`tests/test_autonomous_ticket_intake.py::test_cli_create_incomplete_and_correct_same_id`)
rely on default partial merge when correcting an incomplete ticket. This slice
adds an explicit opt-in `--replace-autonomous-intake` flag on
`planfile ticket update` that:

1. Replaces `inputs.autonomous_intake` with the parsed JSON payload (plus any
   explicit `--repository`, `--executor`, or `--operation` CLI flags passed in
   the same command), clearing stale unknown keys.
2. Preserves the existing partial-merge behavior when the flag is omitted.
3. Fails cleanly with exit code 2 (`BadParameter`) if
   `--replace-autonomous-intake` is passed without `--autonomous-intake`.

## Acceptance criteria

- [x] AC-01: Default `ticket update --autonomous-intake` preserves partial-merge
  compatibility; `--replace-autonomous-intake` clears stale unknown keys and
  requires `--autonomous-intake`.

| Check | Result |
| --- | --- |
| Targeted pytest (`test_autonomous_ticket_intake.py`, `test_autonomous_admission_gate.py`) | `172 passed in 25.70s` |
| `./project/governance-check.sh` | `GOV-PASS: passed (0 errors, 1 warnings)` |
