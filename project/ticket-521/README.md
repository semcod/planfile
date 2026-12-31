# Ticket 521: Classify workspace sync alerts into hard errors vs transient and held items

- **ID**: ticket-521
- **Planfile**: PLF-44534
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

Add `classify_alerts()` and an `alert_classes` breakdown (`transient`, `held`, `hard`) to `planfile.sync.workspace` reports (`Workspace.run()` and `main()` JSON/status output) so transient backlogs (`retry_busy`, `deferred_budget`) and owner-held transitions (`hold_transition`, `hold_conflict`) are clearly distinguished from hard sync errors without dropping any key from `alerts` or changing exit-code semantics.

## Acceptance criteria

- [x] AC-01: Workspace sync report adds `alert_classes` grouping alerts into `transient` (`retry_busy`, `deferred_budget`), `held` (`hold_transition`, `hold_conflict`), and `hard` categories without dropping any alert key.
- [x] AC-02: Existing workspace sync tests continue passing and new unit tests verify classification of `transient`, `held`, and `hard` alerts.
