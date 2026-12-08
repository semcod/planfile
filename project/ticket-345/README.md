# Ticket 345: Expose authoritative store identity and durable claim receipts

- **ID**: ticket-345
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-08
- **Source**: `semcod/planfile#491`

## Goal and scope

Expose authoritative Planfile `store_identity`, canonical `repository`, and
ticket `revision` across authorized queue and single-ticket readers without
breaking existing consumers or leaking raw filesystem paths, and add durable
idempotent claim receipts (`run_id`, `idempotency_key`, expected revision CAS,
and explicit `planned` / `claimed` / `terminal_without_read_back` /
`verified_terminal` outcome classification).

## Acceptance criteria

- [x] AC-01: Expose `store_identity`, canonical `repository`, `ticket_id`, and `revision` across queue (`/tickets`, `/tickets/discovery`, `/tickets/next`) and exact-ticket (`/tickets/{id}`) readers without exposing raw storage paths or breaking existing list/model readers.
- [x] AC-02: Bind `POST /tickets/{id}/claim` (and SDK `Planfile.claim_ticket_with_receipt`) to `store_identity`, `run_id`, and `idempotency_key`, persisting durable claim receipts and rejecting conflicting concurrent claims or revision mismatches (`HTTP 409`).
- [x] AC-03: Distinguish `planned`, `claimed`, `terminal_without_read_back`, and `verified_terminal` outcomes cleanly based on durable claim/completion evidence and explicit read-back confirmation.
- [x] AC-04: Handle lost HTTP responses and idempotent replays by returning the original authoritative claim receipt without duplicate writes or duplicated history entries, and distinguish equal ticket IDs across two independent stores.
- [x] AC-05: Pass isolated unit/API tests (`tests/test_claim_evidence.py`) and `./project/governance-check.sh`.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
