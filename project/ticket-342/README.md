# Ticket 342: Reuse URTLog code2llm artifacts in Planfile MCP

- **ID**: ticket-342
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-30

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION: the user asked to reuse Semcod MCP outputs through
URTLog and UriBus, filter them by repository and use code2llm indexes to plan
follow-up tickets.

Expose repository-scoped history and artifact references in Planfile MCP. Reuse
the configured URTLog bridge and UrnVault access policy, and bind the import to
one exact output and one selected Planfile repository.

## Acceptance criteria

- [ ] AC-01: List recent events and declared artifact references for an exact repository.
- [ ] AC-02: Verify the output event, URN, digest and reader permission before opening bytes.
- [ ] AC-03: Preview code2llm tickets and create them idempotently through the existing MCP mutation guard.
- [ ] AC-04: Cover separated repositories, denied reads, digest drift and repeated imports.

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
