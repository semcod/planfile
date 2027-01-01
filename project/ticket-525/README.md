# Ticket 525: Document safe recovery of workspace tracking echoes (PLF-44537)

- **ID**: ticket-525
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the 2026-12-31 owner request for PLF-44537 (issue #796). Provide a recovery procedure for a GitHub tracking issue copied into a repository store and written back to the same issue.

Use a synthetic example and a read-only check. Require an original projection, matching edit history and a single verified binding before any repair.

Keep application changes in the separate implementation scope. Do not change services, fleet settings, issues, journal entries or project data in this change.

## Acceptance criteria

- [x] AC-01: Show how to distinguish a generated duplicate from unrelated markers, user changes and mismatched identities.
- [x] AC-02: Specify recovery without deleting mirrors, replacing issues, modifying SQLite directly or changing other projects. Require a second read after synchronization.

## Tracking boundary

The protected Validator must independently verify and approve the submitted commit before integration. The instructions confer no permission to edit an issue or to reopen a ticket.

## Verification

Both runs of the 53 workspace tests passed with the pinned and deployed policies. The read-only metadata example distinguished one marker from two. The sample body matched the generated projection byte for byte.
