# Ticket 391: Add offline ApiFit previews to Planfile ask without executing DSL

- **ID**: ticket-391
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-16

## Goal and scope

Add an explicit preview branch before constructing the DSL executor. Restrict results to ticket lists, status filters and one ticket identifier, and keep project context separate.

SESSION_EXECUTION_AUTHORIZATION: User requested further Semcod ApiFit integrations and validation.

## Acceptance criteria

- [x] AC-01: Planfile ask --preview renders Polish and English ticket queries, checks arguments, preserves the project context and supports text, JSON and YAML.
- [x] AC-02: Unsupported or conflicting output and missing ApiFit stop the preview. No preview invokes a command, model or service. Existing commands remain available without ApiFit.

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
