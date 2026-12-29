# Ticket 463: Add repo-scoped Exchange-Bridge proposal review and readback tests

- **ID**: ticket-463
- **Owner**: antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-29
- **Authorization**: `SESSION_EXECUTION_AUTHORIZATION` (user request `kontynuuj` continuing Scope Ecosystem Atlas r6.50)

## Goal and scope

Add Python 3.10+ compatible tests (`tests/test_exchange_bridge_proposals.py`)
covering Scope Ecosystem Atlas r6.50 proposal
`semcod/planfile/atlas-exchange-exchange-proposal-review` by exercising the
existing `planfile.contracts.TicketProposalV1`, `planfile.core.store.PlanfileStore`,
and `planfile.proposal_reconcile` APIs against all 8 repo-scoped `Exchange-Bridge`
draft proposal IDs without modifying `planfile/` runtime code or pushing strategy
content into `.planfile/`.

## Acceptance criteria

- [ ] AC-01: All 8 synthetic `Exchange-Bridge` draft proposals validate under `TicketProposalV1` with unique `proposal_id`/`dedupe_key`, key-order-independent `proposal_hash`, and repo-scoped partitioning.
- [ ] AC-02: `read_local_proposal_bindings` leaves `.planfile/` byte-for-byte unchanged, filters strictly to the target repo, preserves local adaptations (`HOLD`/`BOTH_CHANGED_REVIEW_REQUIRED` and `KEEP_LOCAL`/`LOCAL_ADAPTATION_PRESERVED`), and preserves `UNKNOWN_REVISION` honestly for uncreated repo `tellmesh/uriexchange`.
- [ ] AC-03: `create_return_package` emits a non-authoritative ZIP manifest (`authority: false`, `auto_import: false`, `production_gate: HOLD`, valid 64-hex `report_hash`) without mutating the store.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
