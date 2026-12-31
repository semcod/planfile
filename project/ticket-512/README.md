# Ticket 512: Repair broken links in the Planfile documentation index

- **ID**: ticket-512
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the owner's request to apply the verified Atlas r6.94 documentation repairs. Correct relative links and redirect obsolete generated references to maintained documentation in [the Planfile index](../../docs/README.md).

## Acceptance criteria

- [ ] AC-01: Verify every relative link in the index against the documentation file's directory.
- [ ] AC-02: Resolve GitHub links to files in the current repository at the base revision.
- [ ] AC-03: Preserve the existing active analysis links and generated-section boundaries.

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
| Estimated effort | 44 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
