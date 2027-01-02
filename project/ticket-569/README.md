# Ticket 569: Distinguish a repeated workspace projection from conflicting GitHub markers in read-only observations

- **ID**: ticket-569
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-02

## Goal and scope

Seeded read-only from Planfile ticket `PLF-44653` (https://github.com/semcod/planfile/issues/840).

## Acceptance criteria

- [x] AC-01: Add a bounded diagnostic through the existing read-only observation result, for example its optional drift_kind. Recognize only the canonical repository, store, ticket and exact generated workspace projection, with one identical echo in a single trailing managed section and at most one exact validated radar suffix. An exact older projection must not appear to match the current state. Preserve the duplicate_marker verdict, multiple_markers code and all existing refusal semantics.
- [x] AC-02: Use offline tests for a repeated projection, echoed advisory and human edits, malformed advisory, changed title, store, repository, ticket, issue URL, node, additional text, labels, duplicate bindings and ambiguous delimiters. Preserve the existing identity gate order and never claim verified journal evidence, parity, edit permission or authorship based on these matches.
- [x] AC-03: Keep redaction and the current bounded API read behavior. No extra remote calls, issue edits, local ticket changes, synthetic ownership, changes to live data or deployment. Test the observer and relevant GitHub boundaries before requesting independent validation.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 60/100 |
| Complexity | M |
| Estimated effort | 51 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
