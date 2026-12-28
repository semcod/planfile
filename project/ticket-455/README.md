# Ticket 455: Atlas r6.32 R06 package metadata audit and R07 OQLLM telemetry research

- **ID**: ticket-455
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-28

## Goal and scope

Publish the read-only Atlas r6.32 R06 + R07 report (`docs/analysis/atlas-r632-r06-r07-readback.md` and `.json`) comparing source, PyPI, and installed versions for `planfile`, `regix`, `subactor-subllm`, `taskinity`, and `wellman` (with `miniconda3` systemd blast radius) alongside local read-only research on `semcod/agent-telemetry`, `subactor/subllm`, and `oqllm/user`.

## Acceptance criteria

- [x] AC-01: R06 version matrix, `subactor-subllm` PyPI `1.4.2` vs `v1.14.0` confirmation, and `154` `miniconda3` systemd references are recorded with zero `pip` mutations.
- [x] AC-02: R07 local repo inventory, `semcod/agent-telemetry` independent pytest (`120 passed, 2 skipped`), `observation/v1` reuse boundary, and synthetic status-view example are recorded with zero live session reads.
- [x] AC-03: `wellmanifest/docs` reports zero findings on the new deliverable and `project/governance-check.sh` passes cleanly.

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
| Estimated effort | 58 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
