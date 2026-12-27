# Ticket 446: Advance evidence revisions across clock ties and rollback

- **ID**: ticket-446
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-27

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION covers the operator's request to continue
Scope Atlas r6.12, lane B, tc-03. A priority write using the token observed
before an evidence append can still succeed when the clock repeats or moves
backwards. A whole-second timestamp ending in Z can also mask a later
fractional timestamp in the append response.

Keep the existing timestamp contract and writer lock. Compare instants and
advance the revision on each new evidence or ticket update in both YAML
layouts. Leave observational execution events, replay and historical data
intact. Preserve the existing Atlas ticket and its scope. This ticket covers
the SDK and isolated tests only. Independent review is required for publication.

## Acceptance criteria

- [x] AC-01: A new evidence item advances the effective revision even on a
  tied or regressing clock. Its response agrees with the reopened store.
- [x] AC-02: Both YAML layouts reject a stale write, permit one current
  mutation, and preserve the original journal on replay or conflict.
- [x] AC-03: Mixed UTC offsets and precision retain the latest instant.
  Execution observations keep the existing revision semantics.

## Verification

The original store failed all ten clock regressions. The broader suite
also caught a legacy ticket whose ID exists only on its sprint mapping.
The final run passed all 349 selected tests across 19 modules, including
the eleven regressions. Ruff passed for both Python files.

An isolated cross-check of five clock transitions in each layout found
four accepted stale tokens on the released SDK. With this change, all ten
were rejected and each append response agreed with a fresh SDK read and
the PHP reader for these synthetic rows. PHP writes, history ordering,
release and deployment remain separate checks.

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
