# Ticket 526: Keep workspace tracking issues out of repository sync writeback (PLF-44537)

- **ID**: ticket-526
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the 2026-12-31 owner request for PLF-44537 (issue #796). Keep workspace-managed GitHub tracking issues out of repository imports and prevent writes from existing mirrors.

Classify the full workspace projection at the GitHub read boundary. Preserve the workspace identity when extracting a managed description. Skip repository outbound publication of recognizable copies before preflight and recheck the live issue before any remote mutation.

No service, fleet configuration, workspace journal or live ticket changes in this patch. No new permissions, store cleanup, or changes to the workspace projection.

## Acceptance criteria

- [x] AC-01: Exercise two rounds with clean projections, the duplicated description, edited or conflicting data and pre-existing mirrors. Verify zero repository imports and zero outbound mutations for protected issues.
- [x] AC-02: Keep unrelated GitHub tickets, ordinary markers from a different store and non-GitHub backends working. Verify that write protection runs before label preparation, issue edits and state changes.

## Tracking boundary

The protected Validator must independently verify and approve the submitted commit before integration. Existing local copies must be retained for review. Only the workspace adapter owns their remote tracking issues.

## Verification

The repository importer created a duplicate before the change. The updated provider passed 453 tests, including 19 workspace tracking cases. Offline checks on four original and four duplicated projections produced no imports or writes. The checks used a simulated GitHub provider and left all existing records intact.
