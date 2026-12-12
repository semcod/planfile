# Ticket 365: Ticket done pushes the status change to GitHub

- **ID**: ticket-365
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-12

## Goal and scope

To be completed from human-owned input.

## Acceptance criteria

- [ ] AC-01: Scope is approved by a human owner.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 60/100 |
| Complexity | M |
| Estimated effort | 51 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->

## What changed

`planfile ticket done` marked the ticket locally and left the mapped GitHub issue open:
the auto-sync path was wired into `create`/`update`/`delete` but not into the `done`
shortcut, and a default `direction=both` sync defers a status change it has not observed.

- `ticket done` now accepts `--sync/--no-sync` (default sync) and calls `_auto_sync(... ticket_ids=[id])`,
  the same path `ticket create` uses, so the mapped issue is closed at the moment the work ends.
- `tests/test_ticket_done_auto_sync.py` proves the call and the `--no-sync` opt-out.

## Evidence

- `pytest tests/test_ticket_done_auto_sync.py tests/test_ticket_create_auto_sync.py`: 10 passed
- live: `planfile ticket done PLF-005` → `Updated: PLF-005 → 5`, issue semcod/retire#5 CLOSED

## Follow-up (out of this ticket's scope)

`GOV-PLANFILE-SYNC-002` also expects `.planfile/github.planfile.yaml` to declare
`integrations.github.sync.enqueue_on_done: true`. That file is owned by no
workstream in `.governance/manifest.json` (`.planfile/**` is only partially
listed under `governance`), so changing it from an `application` ticket fails
`GOV-WORKSTREAM-003`. The declaration therefore needs a governance ticket that
first adds `.planfile/**` to the `governance` workstream — this ticket keeps the
behavioural fix and leaves the declarative flag to that ticket.

