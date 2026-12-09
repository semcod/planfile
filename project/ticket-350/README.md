# Ticket 350: Untrack .planfile/sprints and relocate the read-only observer fixtures

- **ID**: ticket-350
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-09

## Goal and scope

Deliver issue semcod/planfile#497 item 3 in the infrastructure workstream.

`.planfile/sprints/backlog.yaml` and `.planfile/sprints/current.yaml` are the
only two tracked files under `.planfile/sprints/`. They are curated queue
snapshots kept in Git for the repository-specific read-only GitHub observation;
the primary checkout carries its own live operational copy of the same files
behind skip-worktree. Untracking them stops `planfile ticket create` and
`planfile sync fleet` from treating this repository as a tracked queue, so the
fleet rotation no longer skips it and no queue change can dirty `main`.

Both reviewed snapshots move to
`.github/fixtures/planfile-terminal-records/{backlog,current}.yaml` byte for
byte, and the observation adapter builds its disposable store from that
fixture. The observation contract is unchanged: the same five qualified
terminal records, read-only provider authority, a disposable local store and
no Git or provider projection.

Operational precondition for the primary checkout: `.planfile/sprints/*.yaml`
are skip-worktree operational data there. Before fast-forwarding the primary
past this commit, copy the live files aside and restore them afterwards,
because Git removes a tracked file from the working tree when the commit
deletes it. The tracked fixture keeps the reviewed snapshots; the primary
keeps its live queue.

Out of scope: issue item 4 (URTLog diagnostic telemetry for `oqllm`).

## Acceptance criteria

- [x] AC-01: `.planfile/sprints/backlog.yaml` and `.planfile/sprints/current.yaml` are no longer tracked, and both files stay on disk in the working checkout as ignored operational data.
- [x] AC-02: The reviewed snapshots are preserved byte for byte as `.github/fixtures/planfile-terminal-records/{backlog,current}.yaml`.
- [x] AC-03: The read-only observation adapter builds its disposable store from the tracked fixture and still proves the same five qualified terminal records; provider authority and persistence stay unchanged.
- [x] AC-04: The scheduled workflow test asserts that the sprint queue is untracked and that the reviewed fixture is tracked.
- [x] AC-05: The focused tests, the full suite, the repository governance check and the host standard check pass for the exact branch head.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 60/100 |
| Complexity | L |
| Estimated effort | 64 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
