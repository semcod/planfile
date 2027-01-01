# Ticket 527: Verify individual workspace tickets against their exact GitHub issues without changes (PLF-44523)

- **ID**: ticket-527
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the 2026-12-31 owner request for PLF-44523 (issue #791). Verify selected workspace tickets against their exact local binding, journal baseline and authenticated GitHub issue. Distinguish machine echoes and retry conditions without disclosing ticket text.

Reuse the independently reviewed observer and account checks. Read only the nominated issues, compare the pinned node and projection with the local journal, and signal stale or ambiguous evidence without changing either side.

No changes to writeback, issue contents, workspace store records, publication or deployed services. No fleet run, implicit recovery, permission changes or mutation of the journal.

## Acceptance criteria

- [x] AC-01: Exercise exact repository and issue identity, projection, duplicate binding and journal evidence on active and terminal tickets. Include missing, conflicting, busy and malformed inputs with no remote or local writes.
- [x] AC-02: Verify redaction and bounded retry signals through the authenticated transport. Recheck the requested tickets through a read-only mount and preserve existing sync behavior.

## Tracking boundary

The protected Validator must independently verify and approve the submitted commit before integration. The user guide is a separate integration slice. Keep existing issue-only checks compatible when the journal is unavailable and mandatory verification was not requested.

## Verification

129 tests passed against the pinned policy. A second run of 90 relevant tests passed against the deployed policy.
An isolated read-only check of 11 selected tickets matched a separate authenticated read of the corresponding GitHub issues and journal.
It distinguished six confirmed records, four duplicated markers and one busy record with a retry time.
The CLI performed no ticket, issue, journal or service changes. Documentation follows under a separate integration workstream.
