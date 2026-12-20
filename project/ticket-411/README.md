# Ticket 411: Optimize fleet sync procache reuse, write coalescing, and request pacing

- **ID**: ticket-411
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-20

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION: User requested fixing `planfile sync fleet` to
effectively use `procache`, reduce GitHub API read/write/query volume by
coalescing writes and avoiding redundant per-ticket reads/writes, handle
transient 502/503/504 readback blips, and pace fleet requests across
repositories.

## Acceptance criteria

- [x] AC-01: `GitHubBackend` avoids PyGithub lazy `pull_request` hydration on
      non-PR issues, coalesces issue updates into a single PATCH, skips no-op
      label/body/state/assignee writes, and preserves `procache` entries when no
      mutation occurs.
- [x] AC-02: Bidirectional (`direction="both"`) outbound sync reuses freshly
      observed inbound remote issue snapshots for readback verification and
      skips redundant remote writes for already-synchronized GitHub tickets.
- [x] AC-03: `sync_fleet` supports inter-repository pacing (`--repo-delay`),
      stops early on `procache` `ProviderCooldownError` / rate limits, and
      recognizes transient 502/503/504 errors.
- [x] AC-04: Regression tests and `./project/governance-check.sh` pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 64/100 |
| Complexity | M |
| Estimated effort | 60 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
