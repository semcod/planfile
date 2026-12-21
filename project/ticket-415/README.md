# Ticket 415: Index deduplication markers from inbound list_tickets and raise default procache read TTL

- **ID**: ticket-415
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-21

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION: User authorized continuing autonomously to
eliminate redundant full-repository `get_issues(state="all")` marker scans when
creating unmapped tickets after an inbound `list_tickets()` pass, and raise the
default `procache` read TTL from 15s to 60s so a single bidirectional sync does
not expire mid-flight.

## Acceptance criteria

- [x] AC-01: Unfiltered `GitHubBackend._list_tickets(state="all")` populates an
      in-memory `_marker_index` reused by `_find_issue_by_markers()` (0 extra
      `get_issues()` calls), updated when `_create_ticket()` creates an issue.
- [x] AC-02: Default `GitHubBackend` `procache` read TTL is raised from `15s`
      to `60s` (still overridable via config/env and invalidated on mutation).
- [x] AC-03: Regression tests and `./project/governance-check.sh` pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 52/100 |
| Complexity | M |
| Estimated effort | 51 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
