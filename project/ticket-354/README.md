# Ticket 354: Idempotent proposal intake for repair proposals

- **ID**: ticket-354
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-10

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
| Impact score | 52/100 |
| Complexity | M |
| Estimated effort | 51 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->

## Implemented scope (TW-082-12)

`Planfile.create_ticket_deduplicated` already deduplicates at the store and
`TicketProposalV1` already forbids authority-bearing fields. What was missing is
the consumer-side entry point that makes the guarantee visible and tested at
bundle level: publishing the same repair proposal twice must not create a second
ticket, even though each run produces a new `artifact_digest`.

`planfile/proposals.py`:

- `load_bundle(source)` — a JSON file or an iterable, 1..500 entries, 10 MiB cap;
- `validate_bundle(bundle)` — every entry through `TicketProposalV1` **before**
  any mutation, so one bad entry admits nothing;
- `admit(planfile, source, *, require_labels, ready, limit, offset, dry_run)` —
  dry-run plan, deterministic pagination ordered by `proposal_id`, review label
  (`needs-human`) unless the bundle is explicitly `ready`, receipts carrying
  `proposal_id`, `proposal_hash`, `dedupe_key`, `ticket_id`, `created`.

Non-goals: no queue, sprint, executor or approval field — the contract forbids
them and intake adds none. Intake does not start work and does not bypass review.

## Verification

- `pytest tests/test_proposal_intake.py -q` → 19 passed.
- Same bundle twice: `created 1 → reused 1`, one ticket, one `dedupe:…` label.
- Changed `artifact_digest`, same `dedupe_key` → same ticket, different
  `proposal_hash`; changed `dedupe_key` → second ticket.
- Invalid or authority-bearing entry → `proposal[N] is invalid`, zero tickets.
- `dry_run` mutates nothing; pagination exposes `next_offset`; `proposal_hash`
  ignores label order and surrounding whitespace.

Execution authorization, merge and publication remain separate from this record.

