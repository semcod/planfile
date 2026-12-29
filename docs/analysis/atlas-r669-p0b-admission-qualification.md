---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "atlas-r669-p0b-admission-qualification",
  "kind": "analysis",
  "version": 1,
  "title": "Atlas r6.69 P0-B native ticket admission qualification",
  "status": "proposed",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2026-12-29",
  "updated": "2026-12-29",
  "review_after": "2027-03-29",
  "source_revision": "cdf25914b8aa1ac2ea2cf5b8003abb096a7695ac",
  "affected_repositories": [
    "semcod/planfile",
    "wellmanifest/autonomy",
    "wellmanifest/wellman"
  ],
  "evidence": [
    "repo://docs/analysis/atlas-r669-p0b-admission-qualification.json",
    "github://wellmanifest/autonomy/pull/54",
    "github://wellmanifest/wellman/pull/257",
    "github://semcod/planfile/pull/688"
  ]
}
---

# Atlas r6.69 P0-B native ticket admission qualification

<!-- docs:section question -->
## Question
Do the merged Autonomy, Wellman and Planfile admission checks agree when run natively, and does Planfile hold, correct and admit tickets as the standard requires?

<!-- docs:section scope -->
## Scope
Autonomy `25f7295`, Wellman `ecb57ca` and Planfile `cdf2591`, with fictional tickets in disposable stores. The live queue was not used. This report grants no authority and records no formal acceptance; production stays on `HOLD`.

<!-- docs:section method -->
## Method
Pinned sources were exported and run in a sandbox with no network and a read-only host filesystem. Each of 41 inputs went to the real Autonomy CLI, the Wellman CLI, the Planfile checker and Planfile's call to the canonical CLI. Fourteen lifecycle steps used the real Planfile CLI, including six parallel processes. The whole set ran twice with the same results.

<!-- docs:section evidence -->
## Evidence
Decisions, exit codes and versions are in [the JSON record](atlas-r669-p0b-admission-qualification.json).

<!-- docs:section facts -->
## Facts
**Result: the decision logic qualifies; the admission gate as a whole does not.**

- All 38 parsed documents gave equal decisions on all four surfaces, covering all 21 reason codes.
- An incomplete ticket was held with stable reasons. An unchanged retry added no ticket or notice. A correction kept the ID and was admitted once, also under six parallel corrections. Six parallel creates with one dedupe key made one ticket.
- Plain and human tickets were unaffected.

| Finding | Observed |
|---|---|
| F1: held tickets can be taken directly | `ticket claim` and `ticket start` succeed through the CLI and API. Claim writes a lease and a `claimed` receipt. Only queue selection checks admission. Autonomy section 8.1 requires admission before task selection or a queue state transition. |
| F2: JSON parsing differs | Autonomy and Wellman reject duplicate keys. The Planfile CLI keeps the last value and admits the ticket. The Planfile checker also admits a document containing `NaN`. |
| F3: deployed versions differ | The central Planfile container has no intake module. The first `wellman` on `PATH` has no `intake` command, although both Wellman installs report 0.29.1. |
| F4: schema and checker differ | The JSON Schema rejects a missing `schema`, the `ticket_id` alias and unknown fields. All checkers admit them. |

Two behaviours were only observed: six parallel creates without a dedupe key made six admitted tickets, and `admission_count` rose to 2 when an admitted ticket became invalid and was corrected again.

<!-- docs:section hypotheses -->
## Hypotheses
F1 probably remains because the admission check was added to the queue filters and not to the claim path. The same direct claim also succeeds for an `actor:human` ticket, so the gap may be older than this contract.

<!-- docs:section limitations -->
## Limitations
- Truncated JSON is `NOT_RUN` on the Planfile surfaces: the probe could not parse it.
- API claim and start were checked in process, not against a deployed server.
- No real executor was run, so it is unknown whether any worker claims tickets without the queue.
- The harness is kept only in the local recovery area; its digest is in the JSON record.

<!-- docs:section recommendations -->
## Recommendations
1. Planfile: refuse claim and start for tickets that fail admission (F1), with CLI, SDK and API tests.
2. Planfile: parse intake JSON strictly (F2).
3. Deploy the intake code to the central container after F1 is fixed, and give the next Wellman build a distinct version (F3).
4. Autonomy: decide whether the schema or the checker is authoritative (F4).
