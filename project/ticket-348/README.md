# Ticket 348: Install uritime-urtlog in the all extra so the central image can enable the URTLog bridge

- **ID**: ticket-348
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-09

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION: the user asked to continue with subactor/platform#731
(enable URTLOG_STATE_DIR and the urtlog package in subactor-planfile-central).

The central image is built from this repository's Dockerfile with
`uv sync --frozen --no-dev --extra all`. The bridge in `planfile/urtlog_bridge.py`
stays inactive unless `urtlog` is importable, so the package has to be installed by
that exact frozen build. Runtime activation (URTLOG_STATE_DIR, mounted state
directory, qualified image promotion) stays outside this ticket.

## Acceptance criteria

- [x] AC-01: `uv lock --check`, `uv sync --frozen --no-dev --extra all --no-editable` and `import urtlog` succeed; uritime-urtlog 0.4.2 resolves from the pinned commit.
- [x] AC-02: `bridge_health_summary()` reports `urtlog_importable: true`, and `enabled: true` once `URTLOG_STATE_DIR` is set.
- [x] AC-03: `bash project/governance-check.sh` passes with the explicit delivery contract for the dependency-manifest paths.
- [ ] AC-04: Independent validation and merge; runtime activation of the central container remains a separate governed step.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 40/100 |
| Complexity | M |
| Estimated effort | 43 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
