# Ticket 537: Protect autonomous intake corrections against concurrent changes

- **ID**: ticket-537
- **Planfile**: PLF-44607
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

PLF-44607 follows the explicit replacement flag in #819. A CLI update builds
a new input document from the ticket it read. Reject that update if another
writer has changed the ticket before the store takes its lock.

SESSION_EXECUTION_AUTHORIZATION comes from the owner's request to execute the
queued Planfile work. It covers this bounded change and a request for independent
review. Dispatch, approval, merge and service activation remain separate.

## Acceptance criteria

- [x] AC-01: Replace the rejected document on the same ID and admit it once, including on replay.
- [x] AC-02: Preserve other ticket fields and reject stale edits without overwriting the newer revision.
- [x] AC-03: Keep default patch behavior and refuse invalid consent, fields or routes.


## Verification

A deterministic second writer changed the prompt after the CLI read the ticket.
Before the fix, both replacement and patch returned success and lost that edit.
With the fix, both attempts return an error and preserve the second writer's
complete ticket. The existing store checks the timestamp while holding its lock.

| Check | Result |
| --- | --- |
| Intake, admission and retry suites | 184 passed |
| Conditional writes, partial updates, completion and workspace | 140 passed, 4 skipped without the optional URIReactor package |
| Same four workspace tests with the pinned URIReactor policy | 4 passed |
| Ruff on both changed Python files | Passed |
| Wellman on this checkout | 0 errors, 7 warnings |

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 52/100 |
| Complexity | M |
| Estimated effort | 54 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
