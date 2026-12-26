# Ticket 442: Rebind a reviewed proposal artifact without a second ticket or completion (tc-03)

- **ID**: ticket-442
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-26

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION covers the operator's request to implement and
supervise Reactor continuity. Scope r6.4 tc-03 requires stable ticket identity
and revision checks. Importing an updated proposal can duplicate a completed
ticket. An ordinary metadata update can enqueue its completion again.

Provide one explicit SDK operation for a reviewed change of the source artifact
digest. Require an external owner decision for the exact transition and verify
its subject against the current store before writing. Qualification is confined
to isolated stores. This ticket authorizes no live ticket changes, releases,
service operations or synchronization.

## Acceptance criteria

- [x] AC-01: Validate both proposals and refuse changes outside the source digest.
- [x] AC-02: Bind the owner decision to a unique native ticket and revision. Refuse stale, ambiguous or mismatched inputs and suppress exact replays.
- [x] AC-03: Preserve the original content, status, execution and history while updating both hashes. Leave completion, allocation and archiving untouched on both YAML layouts.

## SDK contract

The trusted caller reads the native revision and both reviewed bundles.
It supplies an owner verifier from its authenticated execution context.

```python
from planfile.proposals import rebind_artifact

ticket, changed = rebind_artifact(
    pf, native_id, previous=previous, proposed=proposed,
    repository=owner_repo, expected_store_identity=store_identity,
    expected_updated_at=observed_revision, actor=authenticated_actor,
    authorize=verify_owner_decision,
)
```

The verifier must check the complete immutable subject, including the actor,
store, repository, native ticket, prior revision, proposal ID, both proposal
hashes and both source digests. The caller must handle unavailable, expired
or ambiguous owner decisions as refusals. The verifier runs outside the
writer lock. The SDK rechecks the binding and compares the native snapshot
under the writer lock. An exact recorded replay returns `changed=False`.

The correction leaves existing synchronization jobs alone. It never schedules
new work, issues an approval or repairs a missing repository binding.

## Verification

`tests/test_proposal_rebinding.py` covers both YAML layouts, competing
writers, status preservation, prior history longer than 200 entries,
unchanged pending completion, invalid subjects and replay after reopening.
The targeted SDK run passed all 88 tests including the existing proposal
intake and evidence suites.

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
| Estimated effort | 54 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
