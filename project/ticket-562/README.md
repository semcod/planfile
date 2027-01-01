# Ticket 562: Match explicit GitHub ticket delivery to workspace enrollment (PLF-44640)

- **ID**: ticket-562
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

The owner requested a repair for recurring autonomous delivery failures.
PLF-44640 and #834 cover ticket creation with an explicit GitHub integration
in an enrolled workspace. Preserve standalone providers, explicit opt-outs,
other providers and the existing authority of the workspace reconciler.
There is no change to user configuration, services or production.

## Acceptance criteria

- [x] AC-01: Reproduce the preview and creation mismatch and defer a valid enrolled GitHub route with its ticket ID.
- [x] AC-02: Keep admission, integration metadata and retry bindings intact. Exercise opt-outs, invalid routes, permissions and mixed providers.
- [ ] AC-03: Submit the exact tested change for independent verification and read back the publication decision.

## Behavior

Preview and creation check the local enrollment, repository pins, private
fallback and store identity. If a standalone GitHub route also exists it
must agree. The workspace reconciler owns GitHub publication and live
account verification. The CLI reports a pending ticket with its repository.
It retains the original integration list and continues to dispatch other
configured providers. A workspace retry with an explicit GitHub route
leaves the original ticket intact, including its notes and opt-out policy.

## Verification

A disposable workspace with a simulated provider reproduced four CLI
failures after a successful preview. The ticket had already been admitted.
The same sequence now reports deferred delivery, retains one local ID
and returns success for all four calls. Two reconciliation passes create
one issue and then observe it. A conflicting retry leaves the entire
original ticket unchanged. No real GitHub issues were used in the test.

The CLI and admission suites passed 304 tests. Another 166 workspace tests
passed with the repository fixtures and pytest temporary directory layout.
Testless covered all 74 changed executable lines in the CLI module.
Ruff checked all three changed Python files. Independent review is pending.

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
| Estimated effort | 54 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
