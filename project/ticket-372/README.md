# Ticket 372: Add the consumer error catalog README that the logs standard requires

- **ID**: ticket-372
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-12

## Goal and scope

`GOV-LOGS-MISSING` requires `errors/README.md`. Adding it honestly means answering
one question first: **which codes does this repository actually emit?** The answer
is none — `grep -rhoE '"[A-Z]+-[A-Z]+-[0-9]{3}"' planfile/` finds no code
vocabulary, and failures surface as Python exceptions, non-zero exit statuses,
`GOV-*` findings from `wellman`, and provider errors.

- `errors/README.md`: the catalog exists and states that status, maps each layer to
  its real identifier, and defines the exact procedure for the first real code.
- It also explains why `catalog.v1.json` is **not** committed yet: the validator
  pins `contractSha256` against `contracts/logs.contract.v0.5.json` in the adopting
  repository, so a catalog without that adoption would either fail or pin nothing.

## Acceptance criteria

1. `errors/README.md` exists and satisfies the `wellmanifest/logs` consumer
   requirement.
2. It invents no codes and no runbooks for failures that do not exist.
3. `wellman check` no longer reports `GOV-LOGS-MISSING`.

## Evidence

- `wellman check` in this worktree after the change: `GOV-LOGS-MISSING` is gone;
  `GOV-AUTHORITY-LIFECYCLE-MISSING` (worktrees carry no lease documents) and
  `GOV-POA-MISSING` (a separate, contract-sized adoption) remain.
- The procedure in the README names the validator command that will gate the first
  real code: `logs_check.py error-adoption --root . --catalog errors/catalog.v1.json`.

## Acceptance criteria

- [ ] AC-01: Scope is approved by a human owner.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 48/100 |
| Complexity | M |
| Estimated effort | 47 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
