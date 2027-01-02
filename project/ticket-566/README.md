# Ticket 566: Preserve autonomous intake and admission when reading an older Planfile index

- **ID**: ticket-566
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

Seeded read-only from Planfile ticket `PLF-44674` (https://github.com/semcod/planfile/issues/853).

## Acceptance criteria

- [x] AC-01: Reproduce loss of autonomous intake and admission on a synthetic older writer row even when the source signature still matches. Prove the authoritative source is unchanged.
- [x] AC-02: A read-only caller never trusts missing or expired admission. Use an authoritative fallback or a clear stale-index indication. A normal repair converges without modifying YAML or inventing consent.
- [x] AC-03: Verify current rows, mixed versions, index rebuild, read-only and concurrent behavior with focused tests. Keep normal indexed reads bounded.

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
