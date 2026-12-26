# Ticket 440: Measure conditional evidence support on a pinned Planfile wheel (tc-03)

- **ID**: ticket-440
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-26

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION covers the operator's request to supervise
Reactor project continuity. Scope r6.4 tc-03, r64-contract-receipt, requires a
consumer to distinguish two SDK distributions with the same version but
different revision guards. Extend the existing release check on explicit
request and exercise the selected wheel using disposable local tickets.
The owner supplies a trusted artifact digest independently of the wheel.
This measurement grants no authority to publish, deploy or write live data.

## Acceptance criteria

- [x] AC-01: Preserve the default metadata and clean-install results.
- [x] AC-02: Bind an optional measurement to the owner-pinned package and refuse missing or mismatched pins before import.
- [x] AC-03: Verify stale refusal, current append, exact replay and conflict refusal on a fresh isolated store, independently of supplied JSON.

## Consumer check

Run the trusted checker with an independently approved digest. The probe
executes candidate code in a fresh interpreter, using the existing runtime
dependencies and a disposable copy of the wheel's pure Python packages.
Only supply artifacts approved for local execution. This probe records a
specific SDK capability separately from clean-install qualification.

```sh
wellman run --root "$PWD" -- python -m planfile.release_availability --offline \
  --evidence-wheel "$WHEEL" --expected-wheel-sha256 "$APPROVED_SHA256"
```

The optional gate requires `ticket_evidence_cas.ok` and the matching
`wheel_sha256`. A stale evidence attempt races an intervening edit at the
writer lock. The fresh write, replay and conflicting request must leave one
unchanged receipt with no status transition.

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
