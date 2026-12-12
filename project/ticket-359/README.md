# Ticket 359: Resolve GitHub token automatically via config, env, and gh CLI

- **ID**: ticket-359
- **Owner**: agent:opencode (`SESSION_EXECUTION_AUTHORIZATION`)
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-12
- **Issue**: semcod/planfile#514 (`PLF-29391`)

## Goal and scope

Fixes `semcod/planfile#514`: autosync and GitHub sync backends previously only checked `os.environ.get("GITHUB_TOKEN")` in `planfile/sync/github.py`, `planfile/sync/github_projects.py`, `planfile/cli/groups/review/utils.py`, `planfile/cli/groups/apply/utils.py`, and `planfile/cli/groups/auto/commands.py`, failing silently or passing `None` into `Github(None)` whenever `GITHUB_TOKEN` was not exported in the shell.

Introduce one shared helper (`planfile/sync/github_token.py:resolve_github_token`) resolving in order:
1. explicit `token=` / integration config (ignoring empty strings and unresolved `${...}` placeholders),
2. `GITHUB_TOKEN`,
3. `GH_TOKEN`,
4. `gh auth token` (short timeout, no shell, cached in-process),
5. one clear, actionable `ValueError` when no credential source is available.

## Acceptance criteria

- [x] AC-01: `resolve_github_token` resolves explicit config -> `GITHUB_TOKEN` -> `GH_TOKEN` -> `gh auth token` (cached in-process) and raises one actionable error when `required=True` and none is found.
- [x] AC-02: `GitHubReadCache`, `GitHubBackend`, `GitHubProjectsBackend`, `IntegrationConfig.get_integration_backend`, and CLI review/apply/auto helpers all use `resolve_github_token`.
- [x] AC-03: Unit tests (`tests/test_github_token.py`, `tests/test_github_projects.py`, `tests/test_github_metadata_cache_scope.py`), `ruff`, and `./project/governance-check.sh` pass.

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
| Estimated effort | 72 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
