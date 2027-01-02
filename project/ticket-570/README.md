# Ticket 570: Recheck a released workspace issue before the old busy deadline (PLF-44741)

- **ID**: ticket-570
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-02

## Goal and scope

The owner requested a repair for recurring delays in autonomous delivery.
PLF-44741 and #873 cover a managed GitHub issue after its local writer
has released the ticket. Preserve all authority checks, other deadlines,
exclusions and the configured policy. Service rollout is outside scope.

## Acceptance criteria

- [x] AC-01: Reconsider a released, previously observed managed issue on the next pass. Retain active assignments and uncleared leases.
- [x] AC-02: Keep identity, policy, budget, conflict, revision and retry checks. Cover persistent journal transitions and repeated delivery offline.
- [ ] AC-03: Submit the tested head for independent verification and read back the publication decision.

## Behavior

The journal can retain a retry_busy deadline for up to one hour after the
local writer releases a ticket. The next sync pass may reconsider that
wait when the current snapshot and the previous managed issue agree on
repository, number, URL and node. It must still have a local baseline
and both observations need a revision. The usual reconciliation policy
decides what happens next. A new search is unnecessary.

A pending create, shared issue, active writer or uncleared lease keeps its
wait. A competing edit, new assignment or exhausted budget still blocks
the write. All other retry deadlines remain in force.

## Verification

A simulated provider, a persistent journal and the deployed URIReactor
policy reproduced waits of 60, 1920 and 3600 seconds. A completed or
canceled ticket now causes one update on the first pass after release.
Repeated passes cause no further writes. Active writers keep their waits.
The suite also covers a nonterminal transition and a boolean issue number.

All 199 workspace tests and 103 related tests passed. Testless covered
all 15 changed executable lines. Ruff and the format check passed.
Independent review is pending. No services or live issues were used in
the replay.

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
