---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "central-api-0140-rollout",
  "kind": "refactoring-plan",
  "version": 2,
  "title": "Roll out Planfile 0.1.140 to the central API",
  "status": "proposed",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2027-01-01",
  "updated": "2027-01-02",
  "review_after": "2027-04-01",
  "source_revision": "160a98eca3b906af92494e3df7e1eb54d214826a",
  "affected_repositories": [
    "semcod/planfile"
  ],
  "evidence": [
    "repo://docs/analysis/central-api-upgrade-rehearsal-0140.md",
    "github://semcod/planfile/issues/403",
    "github://semcod/planfile/issues/558",
    "github://semcod/planfile/pull/867",
    "github://semcod/planfile/pull/868"
  ]
}
---

# Roll out Planfile 0.1.140 to the central API

<!-- docs:section goal -->
## Goal

Run the central API on 0.1.140, or on a later release that has the features of
steps 1 and 2. The switch must not stop the `coding-agent` queue, must take
seconds and must have a tested way back.

<!-- docs:section current_state -->
## Current state

- **Since 2027-01-02 08:39 CET the central API runs 0.1.141.** The owner started
  the switch. See [the results](../analysis/central-api-switch-0141.md).
- Before the switch the central API ran 0.1.132.
- A [rehearsal on a copy](../analysis/central-api-upgrade-rehearsal-0140.md) lost
  no ticket. With a prepared index the switch took 5.8 s and the return 4.7 s.
- 0.1.140 refuses all 150 ready tickets of the `coding-agent` queue, because they
  have no intake document.

| Group by source text (automatic, approximate) | Tickets |
| --- | --- |
| A. Criteria and file paths | 64 |
| B. Criteria only | 36 |
| C. File paths only | 32 |
| D. Neither | 14 |
| E. Unusual labels | 4 |

<!-- docs:section scope -->
## Scope

The steps below, in this order. A step starts only when the previous one is
accepted. Steps 1 and 2 can run at the same time.

<!-- docs:section non_goals -->
## Non goals

- No consent in the name of the owner.
- No change that lets tickets without consent pass the gate.
- No restore of the store from a copy as a normal way back.

<!-- docs:section evidence -->
## Evidence

The measurements are in the linked analysis. The scripts, logs and the list of
the 150 tickets are in the private recovery folder
`upgrade-rehearsal-20270101` of the primary checkout.

<!-- docs:section target_design -->
## Target design

`planfile storage index-prepare` builds the index of the new version next to the
active one. `planfile storage index-install` checks it, keeps the old index and
replaces the file atomically. `planfile ticket intake-report` shows which ready
tickets the gate refuses and drafts their documents without consent.

<!-- docs:section migration -->
## Migration

Steps 1, 2, 5 and 6 are done. The owner chose to switch before step 3, so the
refused tickets wait for their decisions in the new version. Steps 3, 4 and 7
are still open.

| Step | Work | Who | Ticket | Done when |
| --- | --- | --- | --- | --- |
| 1 | Supported commands that prepare and install an index | coding agent | #860 (PLF-44705) | merged and released |
| 2 | Report of refused tickets and drafts of intake documents | coding agent | #861 (PLF-44706) | merged and released |
| 3 | Decide for each group: approve, complete, postpone or cancel | owner | #558 | every ready ticket has a decision |
| 4 | Write the approved documents through the API, first for five tickets, then for the rest | operator, after step 3 | #558 | the gate accepts every approved ticket |
| 5 | Build the image of the release from steps 1 and 2; repeat the rehearsal with this image on a new copy | operator | #558 | the decision script says GO |
| 6 | Switch the central API | operator, after a separate approval by the owner | #558 | the checks below pass |
| 7 | Measure the 503 periods for 24 hours, then decide about #403 | operator | #403 | a comment with the measurements |

### Step 4 in detail

0.1.132 keeps an intake document when it is written, but hides it from reads and
removes it when `inputs` is changed (#710). Write the documents shortly before
the switch and check them again directly after it.

### Step 6 in detail

1. Record the running image, container settings and ticket counts.
2. Prepare the new index from the live store while 0.1.132 runs.
3. Stop the old container, but keep it. Keep its index.
4. Install the prepared index and start the new container on the same volume.
5. Run the checks. If one fails, return to the old version at once.

<!-- docs:section acceptance -->
## Acceptance

- Discovery answers 200 within 30 s after the start.
- The number of tickets and the states of the current sprint are the same as
  before the switch, except for changes made meanwhile.
- Every approved ticket can be claimed. A ticket without consent is refused.
- Creating, changing and completing a test ticket works.
- The clients of the API report no new errors for 30 minutes.

<!-- docs:section validation -->
## Validation

CoTutorial runs the rehearsal and the switch as scenarios with one check per
step and a decision from recorded measurements. Each run leaves a receipt. A
receipt is evidence and never an approval.

<!-- docs:section rollback -->
## Rollback

Stop the new container, install the kept old index and start the old container on
the same volume. The stopped 0.1.132 container and its index are kept for this.
A return can leave the queue unavailable for about two minutes. Change the program only. On copied files the first new ticket
took 299 s, so do not restore the data unless it is damaged. After a return and
a new upgrade, check the intake documents again.

<!-- docs:section risks -->
## Risks

- Many writes between preparing and installing the index can cause a full rebuild
  of several minutes. Keep this time short.
- Approving many tickets at once can start much work at once. Start with five.
- Short 503 periods of up to about 2 s during writes remain. If they still
  matter after step 7, a read could wait briefly for a write in progress.

<!-- docs:section ownership -->
## Ownership

`semcod/planfile` owns the code and this plan. The owner decides steps 3 and 6.
Nothing in this plan is an approval of a deployment.
