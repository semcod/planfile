# Ticket 374: Auto-sync API-created tickets to configured integrations

- **ID**: ticket-374
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-12

## Goal and scope

`POST /tickets` created the local ticket and returned; it never invoked the
integration sync path. The CLI `ticket create` already publishes by default and
uses the durable GitHub retry queue. The SDK default from ticket-357 only set
the ticket's `integration` field, and the API fast path bypassed even that
default, so API clients needed a separate `planfile sync` run.

This ticket makes API creation behave like `planfile ticket create`:

- resolve default integrations from project configuration, an explicit
  `integration` list on the request, or a `github-repository:`/
  `repository:owner/repo` label;
- schedule `planfile.sync.auto.run_auto_sync` after the response so a slow
  provider never delays local ticket creation;
- route GitHub to the ticket's repository when one is supplied, otherwise to
  the configured default;
- retain the local ticket and a failed durable retry when the provider is
  unavailable;
- skip tickets ingested from GitHub (`external-key:`,
  `github-issue-ingest:`, `github-issue:`) to avoid feedback loops;
- report the route in `X-Planfile-Auto-Sync` and
  `X-Planfile-Auto-Sync-Targets`;
- accept `auto_sync: false` and an explicit `integration: [...]` in
  `TicketCreate`.

Out of scope: changing sync backends, receipts, or the CLI's existing behavior.

## Acceptance criteria

- [x] API creation schedules GitHub publication by default when the project
      config or a routing label identifies a repository.
- [x] `auto_sync: false` skips publication; no remote target yields
      `local-only`.
- [x] Ingested tickets are reported as `already-mapped` and are not republished.
- [x] A label, explicit mapping, or project default resolves the GitHub
      repository; the label wins over the default.
- [x] The background sync creates the remote issue and records the mapping in
      the ticket and receipt (fake backend test).
- [x] A provider failure retains the local ticket and records a failed retry
      entry.
- [x] Targeted suite: 45 passed, 9 new; `ruff check` and `ruff format --check`
      pass.
- [ ] Central Planfile 0.1.130+ deployed with the integration configuration and
      a GitHub token (PLF-34939).

## Evidence

- `planfile/sync/auto.py` — default routing, background publication, retry.
- `planfile/api/server.py` — `TicketCreate.integration`, `auto_sync`, default
  scheduling and response headers.
- `tests/test_api_ticket_sync.py` — API scheduling, routing, failure handling,
  fake-backend publication.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 72/100 |
| Complexity | L |
| Estimated effort | 70 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
