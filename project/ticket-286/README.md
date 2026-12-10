# Ticket 286: Prevent cross-repository Planfile ticket ID collisions with an opt-in shared allocator

- **ID**: ticket-286
- **Owner**: agent:devin
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-11-17

## Goal and scope

Supersedes the unallocated draft ticket-280 (scope approved by the human owner on
2026-11-17; source finding maskservice/c2004#741). Each repository keeps its own
`next_id`, so repositories sharing the `PLF` prefix issue the same identifier for
different tickets. Add an opt-in shared high-water allocator
(`workspace_allocator` in `.planfile/config.yaml`) that every reservation passes
through under an exclusive lock, plus `planfile allocator seed|status|check` to
seed the shared high-water and detect existing cross-repository collisions.
Existing collisions are reconciled with notes, never renumbered.

## Acceptance criteria

- [x] AC-01: Scope is approved by a human owner.
- [x] AC-02: With a shared allocator, consecutive `ticket create` in two repositories never return the same number.
- [x] AC-03: A corrupt, foreign or locked allocator state refuses allocation without changing `next_id`.
- [x] AC-04: `planfile allocator check` exits 1 and names every ID present in more than one project.
- [x] AC-05: Without `workspace_allocator`, allocation behaves exactly as before.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
