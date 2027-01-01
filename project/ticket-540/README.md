# Ticket 540: Avoid redundant same-day forensic date marker writes under the store lock

- **ID**: ticket-540
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

Seeded read-only from Planfile ticket `PLF-44574` (https://github.com/semcod/planfile/issues/815).

## Acceptance criteria

- [x] AC-01: Reproduce duplicate writes in a deterministic test using an existing regular live log and a canonical same-day .logs.dsl.date marker. Prove 12 concurrent creates persist 12 unique IDs, keep expected events and avoid redundant marker writes. Avoid wall-clock assertions.
- [x] AC-02: Only reuse the same-day marker when the live log and exact canonical marker are present and regular. Preserve missing-file recovery, malformed or noncanonical marker repair, rotation at date changes and existing path safety. Cover each boundary.
- [ ] AC-03: Keep the ten-second lock default, locking semantics, CAS, all durable journal and event fsync calls, recovery, order and publication checks. Run the forensic and concurrency suites, the consuming Taskinity regression and required independent validation. No live deployment or release.

## Validation

Twelve concurrent creations previously wrote the same canonical date 24 times.
The regression records zero such writes and verifies all twelve unique IDs and
the order of the durable events in both logs. An absent log, a malformed marker
or a UTC date change still takes the recovery or rotation path. The ten-second
lock limit and event flushes are unchanged.

The affected suites passed 165 tests under Wellman, including lock, conditional
write, projection, journal and evidence-clock checks. The disk run passed all 48
projection, concurrency and allocator journal tests. Both Taskinity creation
cases passed on disk with the local candidate loaded. The larger suite used
memory-backed test data after an earlier disk run hit the store lock limit.
All 38 added executable statements were covered. Independent validation remains
pending. No deployment or release is included.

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
