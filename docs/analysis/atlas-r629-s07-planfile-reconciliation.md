---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "atlas-r629-s07-planfile-reconciliation",
  "kind": "analysis",
  "version": 1,
  "title": "Atlas r6.29 S07 read-only Planfile reconciliation across 104 projects and 14 candidates",
  "status": "proposed",
  "owner": "semcod/planfile",
  "created": "2026-12-28",
  "updated": "2026-12-28",
  "review_after": "2027-01-28",
  "source_revision": "dc26c4ea989bac710e917d15eb3d3cd3e75750e3",
  "affected_repositories": [
    "semcod/planfile"
  ],
  "evidence": [
    "repo://semcod/planfile/docs/analysis/atlas-r629-s07-planfile-reconciliation.json",
    "receipt:atlas:r6.29:planfile-review-index-r629"
  ]
}
---

# Analiza: Atlas r6.29 S07 read-only Planfile reconciliation (104 projects, 256 proposals, 14 candidates)

<!-- docs:section question -->
## Question

Which of the 256 canonical Atlas r6.29 Planfile proposals (104 projects) and 14 unadmitted research candidates (`Testwins`, `URIReflect`, `MaskService/c2004`) already exist in local `.planfile` stores, which are `absent` or `UNKNOWN`, and what SDK version drift blocks safe import?

<!-- docs:section scope -->
## Scope

Read-only reconciliation of `planfile-review-index-r629.json` and all 107 referenced `planfile.ticket-proposal.v1` files against local `/home/tom/github/<org>/<repo>/.planfile/sprints/` stores and installed `planfile` SDK environments. Zero writes, zero imports, `auto_import=false`, `execution_authority=false`.

<!-- docs:section method -->
## Method

Loaded all 256 canonical and 14 candidate proposals, verified schema and global uniqueness of `proposal_id` and `dedupe_key`, unwrapped local `.planfile/sprints/*.yaml.fast.json` (`data.sprint.tickets`) and `.yaml` files strictly read-only (skipping `.tmp` files), and matched by authoritative identity (`dedupe_key` label or `Canonical Scope ID:` line) to avoid false matches on cross-referenced dependencies.

<!-- docs:section evidence -->
## Evidence

Machine-readable summary and per-repository counts: [atlas-r629-s07-planfile-reconciliation.json](atlas-r629-s07-planfile-reconciliation.json).

| Group | Total | `existing` | `reconcile` | `ambiguous` | `absent` | `UNKNOWN` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Canonical proposals (104 projects) | 256 | 242 | 0 | 0 | 0 | 14 |
| Unadmitted candidates (3 packs) | 14 | 0 | 0 | 0 | 10 | 4 |

<!-- docs:section facts -->
## Facts

1. **SDK version drift confirmed across local environments**: CLI binary & pyenv `0.1.132`, `miniconda3` & `semcod/planfile/.venv` `0.1.131`, `uritime/urireactor/.venv` `0.1.129` (rebind behavior differs between `0.1.129` and `0.1.132`).
2. **All 242 locally reachable canonical proposals already exist 1:1** across 95 readable `.planfile` stores (`5,468` local tickets scanned; `0` duplicates, `0` title drift, `0` ambiguous): `163 done`, `58 open`, `12 in_progress`, `7 review`, `2 blocked`.
3. **14 canonical proposals are `UNKNOWN`** because 7 target repositories are not cloned locally (`onitok/onitok` 6, `heyasa/pagevm-wasm` 2, `onmykey/hid` 2, `oqlos/org-metadata` 1, `prototypowanie/paxlet` 1, `prototypowanie/uripot` 1, `tom-sapletta-com/onlydsl` 1); `prototypowanie/atlas` (missing) and `wellmanifest/project-evidence` (no `.planfile`) each carry `0` proposals.
4. **14 unadmitted candidates remain unimported**: `semcod/testwins` (`7 absent` vs 24 local tickets), `maskservice/c2004` (`3 absent` vs 2,383 local tickets; orphaned `.tmp` sprint files observed), `uritime/urireflect` (`4 UNKNOWN`, repo absent locally).

<!-- docs:section hypotheses -->
## Hypotheses

Bulk-importing the 256 canonical proposals would add zero genuinely missing tickets across all 95 locally cloned repositories and risks re-opening or duplicating the 163 already `done` tickets if executed from a `0.1.129` environment.

<!-- docs:section limitations -->
## Limitations

Eight repositories are absent locally (`14` canonical + `4` candidate proposals remain `UNKNOWN`), local `.planfile` stores were inspected without running the native `planfile` import validator, and no live GitHub/central Coding Agent queue sync was mutated.

<!-- docs:section recommendations -->
## Recommendations

1. **Do not bulk-import canonical proposals**: keep all 242 matched canonical IDs bound to their existing local tickets and preserve the `163 done` statuses.
2. **Align Planfile SDK to `0.1.132`** in `uritime/urireactor/.venv` (`0.1.129`) and `miniconda3` (`0.1.131`) before any authorized `rebind` or candidate import.
3. **Admit research candidates selectively**: review the `7 absent` `semcod/testwins` and `3 absent` `maskservice/c2004` candidates individually with their owners (`auto_import=false`); keep `uritime/urireflect` (`4`) and the 7 uncloned repos (`14`) as `UNKNOWN`.
