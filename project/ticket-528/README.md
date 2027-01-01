# Ticket 528: Document read-only verification of individual workspace issues (PLF-44523)

- **ID**: ticket-528
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the 2026-12-31 owner request for PLF-44523 (issue #791). Document the reviewed verification command and help operators distinguish a stale binding from a transient synchronization delay.

Present a copyable, read-only command for exact tickets. Explain the existing and required journal modes, exit codes, identity checks and retry hints with synthetic IDs.

Keep the implementation from the first approved slice unchanged. Preserve service settings, journal contents, other stores, issues and permissions.

## Acceptance criteria

- [x] AC-01: Verify the documented invocation against the merged command. Check exit codes, bounded input, exact identity and retry fields in an isolated read-only environment.
- [x] AC-02: Check the existing operational guide and recovery link. Keep product code and unrelated paths unchanged and verify all declared controls.

## Tracking boundary

The protected Validator must independently verify and approve the submitted commit before integration. Read-only observations grant no authority. The implementation and this guide each require independent review.

## Verification

The documented invocation returned code 0 for two synchronized completed tickets, code 1 for two duplicated markers, and code 2 for a missing synthetic journal.
The checks ran on a read-only mount. All 90 workspace tests and the governance check passed. The application code from #804 is unchanged.
