---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "central-api-upgrade-rehearsal-0140",
  "kind": "analysis",
  "version": 1,
  "title": "Rehearsal of the central API upgrade from 0.1.132 to 0.1.140",
  "status": "proposed",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2027-01-01",
  "updated": "2027-01-01",
  "review_after": "2027-04-01",
  "source_revision": "160a98eca3b906af92494e3df7e1eb54d214826a",
  "affected_repositories": [
    "semcod/planfile"
  ],
  "evidence": [
    "github://semcod/planfile/issues/403",
    "github://semcod/planfile/pull/839",
    "github://semcod/planfile/pull/854",
    "github://semcod/planfile/pull/855"
  ]
}
---

# Rehearsal of the central API upgrade from 0.1.132 to 0.1.140

<!-- docs:section question -->
## Question

Can the central API move from 0.1.132 to 0.1.140 and back without lost tickets
and without a long outage?

<!-- docs:section scope -->
## Scope

A copy of the central store from 2027-01-01: 30,687 indexed tickets, about 2,400
of them in the current sprint. The containers had no network. The live service
and its volume were not changed. This is no deployment.

<!-- docs:section method -->
## Method

CoTutorial ran three scenarios. Each step starts only when the previous one
passed, and a script decides from the recorded measurements.

1. Versions in the order 0.1.132, 0.1.140, 0.1.132, 0.1.140.
2. The remaining steps of the first scenario, after one wait limit was exceeded.
3. The same switch with an index that was built before.

In each phase three tickets were created, changed and completed while a client
read the discovery list about every 0.1 s. The host was busy (load 45 to 80).

<!-- docs:section evidence -->
## Evidence

| Phase | Version | Discovery ready after | Longest 503 period | All 503 periods |
| --- | --- | --- | --- | --- |
| 1 | 0.1.132 | 0.9 s | 18.8 s | 27.8 s |
| 2 | 0.1.140 | 208 s | 10.1 s | 24.5 s |
| 3 | 0.1.132 | 197 s | 12.6 s | 26.0 s |
| 4, first attempt | 0.1.140 | more than 300 s | not measured | not measured |
| 4, index ready | 0.1.140 | 1.1 s | 2.2 s | 9.0 s |
| 5 | 0.1.132 | 214 s | 21.7 s | 30.2 s |
| 6, prepared index | 0.1.140 | 5.8 s | 2.0 s | 6.7 s |
| 7, prepared index | 0.1.132 | 4.7 s | 26.4 s | 40.4 s |

The CoTutorial receipts, scripts and logs are in the private recovery folder
`upgrade-rehearsal-20270101` of the primary checkout.

<!-- docs:section facts -->
## Facts

- After every switch the compared tickets were the same: none missing, none
  extra, none with another status, name, state, description or priority.
- All writes succeeded in both versions.
- **A switch without a prepared index failed the rule of 120 s.** #839 changed
  the revision of the read projection, so the index is rebuilt in full, also
  after a return.
- **With a prepared index both directions passed the rule of 30 s.**
- A ticket without consent stayed refused, also after a return to 0.1.132, a
  change of its inputs there and a new upgrade (#710).
- **0.1.140 refuses all 150 ready tickets of the `coding-agent` queue.** None of
  them has an intake document with scope, criteria and consent. The 16 ready
  tickets of other queues are not refused.
- On copied files the first new ticket took 299 s. The allocator cache knows
  files by inode and change time, so a copy makes it invalid.

<!-- docs:section hypotheses -->
## Hypotheses

The shorter 503 periods of 0.1.140 come mainly from #854, which updates the
index when a finished ticket is archived. The other changes between the two
versions were not measured separately.

<!-- docs:section limitations -->
## Limitations

- Each phase had nine writes on a busy host. The times show a direction, not an
  exact improvement.
- Only nine writes happened between the preparation of the index and its use. On
  the live store there can be more; a large difference can start a full rebuild
  again.
- The rehearsal used the dependencies of the old image, not a new image.

<!-- docs:section recommendations -->
## Recommendations

1. Do not switch before the owner decided about the 150 ready tickets.
2. Build the new index before the switch and keep the old one for a return.
3. For a return, change the program only. Do not restore the data from a copy.
4. Repeat scenario 3 with the final image shortly before the switch.
