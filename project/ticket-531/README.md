# Ticket 531: Match managed description section in terminal workspace projection

- **ID**: ticket-531
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

`SESSION_EXECUTION_AUTHORIZATION`: User directed autonomous continuation (`kontynuuj`) on 2027-01-01 to resolve live autonomy blockers.
Root cause verified on `PLF-44510` (`prototypowanie/fabless#151`, `planfile-workspace-github.service` `exit=2`, 19 retries):
`planfile/sync/workspace.py` stores the exact `projection()` hash (`fd105edf...`), and `planfile/sync/github.py` later appends a delimited `<!-- planfile:description:start --> ... <!-- planfile:description:end -->` advisory section. When the ticket transitions locally to `done` and remotely to `closed/completed`, `_terminal_projection_matches` fails solely on `revision` drift and loops in `hold_conflict` forever.

Fix `_terminal_projection_matches` in `planfile/sync/workspace.py` to accept a trailing, unique, well-ordered `<!-- planfile:description:start -->...<!-- planfile:description:end -->` section (reusing `GitHubBackend._description_bounds`) only when the prior baseline equals `original`, `view(raw) == remote`, the title matches, and the text before the section matches `payload["body"] + "\n\n"` byte-for-byte. Preserve `managed = False` on baseline update and fail closed on any prefix/suffix edit or malformed/duplicate markers.

## Acceptance criteria

- [x] AC-01: Terminal agreement observes a closed managed issue with an exact trailing `planfile:description` section without remote mutation, clears `hold_conflict`, and marks `managed=False`.
- [x] AC-02: Any edit before or after the managed section, duplicate/inverted markers, or title edit keeps `terminal_projection_matches=False` and `hold_conflict`.
- [x] AC-03: Targeted pytest suite (`tests/test_workspace_github.py`), `ruff check`, and `./project/governance-check.sh` pass.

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
