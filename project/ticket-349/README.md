# Ticket 349: Guard silent local-only ticket create and add a priority fleet sync lane

- **ID**: ticket-349
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-09

## Goal and scope

Deliver issue semcod/planfile#497 items 1 and 2 in the application workstream.

Item 1: `planfile ticket create` in a GitHub-bound checkout must never silently
create a local-only ticket. When `integrations.github.repo` is not configured and
the `origin` remote points at GitHub, the command must warn with the exact
remedy (`planfile config set integrations.github.repo <owner/repo>`) or fail,
following the `integrations.github.sync.local_only_policy` setting (`warn` by
default, `error`, `off`; the `PLANFILE_LOCAL_ONLY_POLICY` environment variable
overrides it). A configured repository, an explicitly routed `-i github` ticket,
a non-GitHub origin and an explicit `--no-sync` produce no notice.

Item 2: `planfile sync fleet` must run a priority lane. Repositories holding
active local work (open or in_progress tickets in a non-archived sprint) and
especially critical or high priority work are synchronized before the
oldest-last-sync rotation, so a bounded `--max-projects` rotation reaches busy
repositories first. `--no-priority-lane` restores the previous rotation exactly.

Out of scope here: issue item 3 (untracking `.planfile/sprints`) belongs to the
infrastructure workstream and is delivered by a separate coordinated ticket;
issue item 4 (URTLog diagnostic telemetry for `oqllm`) is not part of this
delivery.

## Acceptance criteria

- [x] AC-01: A GitHub-bound checkout without `integrations.github.repo` emits an actionable local-only warning naming the detected `owner/repo`, the `planfile config set integrations.github.repo <owner/repo>` remedy and the created ticket id; the ticket itself is still created.
- [x] AC-02: The same situation exits with code 2 and creates no ticket when `integrations.github.sync.local_only_policy` is `error`; `--no-sync` and the `off` policy silence the notice.
- [x] AC-03: A configured `integrations.github.repo` and a non-GitHub origin produce no notice, and `--dry-run` previews the local-only route with the same remedy.
- [x] AC-04: Fleet sync ranks repositories with active or critical/high priority local work ahead of the oldest-last-sync rotation, reports the lane size, and `--no-priority-lane` preserves the previous ordering exactly.
- [x] AC-05: The focused regression tests, the full suite, the repository governance check and the host standard check pass for the exact branch head.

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
| Estimated effort | 57 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
