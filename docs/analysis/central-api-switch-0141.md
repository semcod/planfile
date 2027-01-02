---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "central-api-switch-0141",
  "kind": "analysis",
  "version": 1,
  "title": "Switch of the central API from 0.1.132 to 0.1.141",
  "status": "implemented",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2027-01-02",
  "updated": "2027-01-02",
  "review_after": "2027-04-02",
  "source_revision": "7ea9938217f9e51e3bbf520acc11fed075bedb60",
  "affected_repositories": [
    "semcod/planfile"
  ],
  "evidence": [
    "repo://docs/refactoring/central-api-0140-rollout.md",
    "github://semcod/planfile/pull/867",
    "github://semcod/planfile/pull/868",
    "github://semcod/planfile/issues/403"
  ]
}
---

# Switch of the central API from 0.1.132 to 0.1.141

<!-- docs:section question -->
## Question

Did the switch to 0.1.141 keep all tickets and shorten the outages of the queue?

<!-- docs:section scope -->
## Scope

A rehearsal on a copy of the store and the live switch on 2027-01-02. The first
21 minutes after the switch are covered.

<!-- docs:section method -->
## Method

CoTutorial ran both. In the rehearsal each version had two phases with nine
writes, while a client read the queue about every 0.1 s. The live switch used a
prepared index, kept the old container and would have returned to it after a
failed check. The owner started it.

<!-- docs:section evidence -->
## Evidence

| Rehearsal | 0.1.132 | 0.1.141 |
| --- | --- | --- |
| Queue unavailable or slow in one phase | 158.3 s, 139.4 s | 10.2 s, 8.3 s |
| Ready after the start | 4.0 to 121.9 s | 0.9 to 1.0 s |
| Installing the prepared index | none | 18.9 to 36.1 s |

Receipts and logs are in the private recovery folders
`upgrade-rehearsal-0141-20270102` and `central-switch-0141-20270102`.

<!-- docs:section facts -->
## Facts

- The live API was unavailable for 32.7 s. All 2,443 tickets of the sprint were
  present and unchanged. Creating, changing and completing a ticket worked.
- In 21 minutes there were 3 answers 503 and no exceptions. In the last hour of
  0.1.132 there were 107 answers 503.
- No ticket was lost in the rehearsal, also after a return to 0.1.132.
- The decision script said NO_GO twice. In the first run an open 503 period of
  0.1.132 was not counted, so the comparison was not valid. In the second run
  only 0.1.132 broke the two failed rules.
- 142 of 157 ready tickets of the `coding-agent` queue are refused until they have
  an approved intake document.

<!-- docs:section hypotheses -->
## Hypotheses

The shorter outages come mainly from #854, which updates the index when a
finished ticket is archived. The changes were not measured separately.

<!-- docs:section limitations -->
## Limitations

- The load of the host changed during the rehearsal (11 to 24).
- 21 minutes do not show rare failures.

<!-- docs:section recommendations -->
## Recommendations

1. Measure the 503 periods over 24 hours and then decide about #403.
2. Decide about the 142 refused tickets one by one.
3. Keep the stopped 0.1.132 container until the measurement is done. A return can
   make the queue unavailable for about two minutes.
