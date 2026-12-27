# Ticket 450: Resume native ticket evidence in durable journal order

- **ID**: ticket-450
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-27

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION covers the operator's request to continue
Scope Atlas r6.13 lane B, specifically resumable evidence for tc-08.
An imported entry may be appended after a client read the journal while
its timestamp is at or before the latest displayed entry. Expose read-only
pages of sanitized metadata in the existing journal's append order. Bind
the cursor to the native store, ticket and acknowledged metadata prefix.
Keep this position separate from the revision used for conditional writes.
Taskinity transport adoption, package release and target acceptance remain
separate.

## Acceptance criteria

- [x] AC-01: Both YAML layouts resume after reopen without losing delayed
  records, timestamp ties or repeated metadata.
- [x] AC-02: A cursor from a different store or ticket is refused. Rewriting
  or truncating the acknowledged metadata prefix requires a fresh read.
- [x] AC-03: The read route exposes only bounded metadata, skips execution
  observations and waits for a complete JSONL record. It does not mutate
  the store and advertises its contract through service discovery.

## Read contract

The cursor on the evidence page refers to the acknowledged metadata prefix
in journal order. It is an opaque read position and grants no authorization.
Continue until `has_more` is false and retain the cursor for the next poll.
The reader validates the visible prefix on each request. It returns up to
200 entries per page and applies record and page size bounds. A partial
final line remains pending. A rewritten prefix or invalid complete line
returns an explicit conflict.

The 16 targeted regression cases passed across both YAML layouts. They
exercise delayed events, equal timestamps, identical metadata, scope
binding, partial writes and malformed records. All tests use generated
local tickets.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 60/100 |
| Complexity | L |
| Estimated effort | 64 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
