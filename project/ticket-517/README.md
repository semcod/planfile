# Ticket 517: Record safe auto-sync error codes instead of bare ValueError

- **ID**: ticket-517
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

In `subactor-planfile-central-595-20261214`, `1111` failed rows in
`/workspace/.planfile/sync/github.retry.sqlite3` recorded only the opaque class
name `ValueError` because `planfile/sync/auto.py` stored `type(exc).__name__`
when `resolve_github_token(required=True)` raised
`ValueError(MISSING_GITHUB_AUTH_MESSAGE)`.

Classify auto-sync exceptions into safe `[A-Za-z0-9_]{1,80}` codes before
recording them in the report, warning log, and retry journal:
- Map `ValueError(MISSING_GITHUB_AUTH_MESSAGE)` to `github_token_missing`.
- Preserve existing safe `ValueError` internal codes matching `[A-Za-z0-9_]{1,80}`.
- Fall back to `type(exc).__name__[:80]` for arbitrary messages so provider
  details and secrets are never persisted.

## Acceptance criteria

- [x] AC-01: `ValueError(MISSING_GITHUB_AUTH_MESSAGE)` is recorded as `github_token_missing` in both the auto-sync report/log and `github.retry.sqlite3`.
- [x] AC-02: Safe internal `ValueError` codes matching `[A-Za-z0-9_]{1,80}` are preserved while arbitrary error strings fall back to `type(exc).__name__[:80]`.
- [x] AC-03: Focused unit tests, `./project/governance-check.sh`, and `wellman check` pass with 0 errors.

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
