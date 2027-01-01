# Ticket 541: Verify the exact GitHub description after removal of a repeated ticket identity

- **ID**: ticket-541
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

Seeded read-only from Planfile ticket `PLF-44569` (https://github.com/semcod/planfile/issues/809).

## Acceptance criteria

- [x] AC-01: Reproduce an ordinary bound repository ticket with the same identity outside and in its managed section. Verify one canonical description, strict successful readback and repeat receipt reuse without another edit. Preserve external text and the full local record.
- [x] AC-02: Fail closed on identity, content, status, node or repository drift and ambiguous or absent evidence. Keep non-GitHub comparisons strict and workspace projections protected before any mutation. Exercise actual adapter and receipt paths plus negative controls.
- [ ] AC-03: Test against the same captured subjects offline with no traffic or issue contents in source. Run affected integration suites and independent publication. No policy waiver or changes to credentials, unit, schedule or unrelated source paths.

## Validation

The previous readback accepted eight of 60 ordinary imported issues. In an
offline replay with the real provider and outbound receipts, all 60 matched
both before and after the simulated edit. A second publication reused each
receipt without another edit. The replay rejected 600 negative controls.
Captured descriptions and external identifiers stayed outside the patch.

The provider checks the complete external marker and the managed section.
The updater checks a supplied GitHub node on the same issue it edits.
A node without a usable mapping cannot trigger a new issue. The workspace
guard remains in force. Other providers still compare exact descriptions.

The registered Wellman run passed 1,147 tests in 47 files with private
fixtures and the enrolled URIReactor module, covering all 83 added source
statements. Ruff passed. Governance reported its existing path ownership
warning. Independent review remains pending. No live sync, release or
deployment is included.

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
| Estimated effort | 54 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
