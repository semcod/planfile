---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "atlas-r693-queue-reconciliation-readback",
  "kind": "analysis",
  "version": 1,
  "title": "Atlas r6.93: pełne rozliczenie 256/256 zadań kanonicznych i mapa aliasów (2026-12-31)",
  "status": "proposed",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2026-12-31",
  "updated": "2026-12-31",
  "review_after": "2027-03-31",
  "source_revision": "65f056b665fe37d352f7be3cb0e62644c353ded6",
  "affected_repositories": [
    "semcod/planfile",
    "onitok-com/onitok-com",
    "pagevm/pagevm",
    "dockuri/paxlet",
    "uri-pot/old_uripot",
    "onmykey/hid.onmykey",
    "oqlos/.github",
    "tom-sapletta-com/onlyDSL",
    "cotutorial/cotutorial",
    "prototypowanie/fabless",
    "semcod/fixos",
    "semcod/fixmem"
  ],
  "evidence": [
    "repo://docs/analysis/atlas-r693-queue-reconciliation-readback.json",
    "github://semcod/fixos/pull/354",
    "github://semcod/fixmem/pull/39"
  ]
}
---

# Atlas r6.93: pełne rozliczenie 256/256 zadań kanonicznych i mapa aliasów (2026-12-31)

<!-- docs:section question -->
## Question
Czy wszystkie `256` kanonicznych zadań (`CANONICAL_LINKED`) z Atlasu `r6.93-20261231-130909Z` istnieją w lokalnych magazynach `.planfile` i które rzekome braki wynikają z rozbieżności nazw org/repo lub klasy `ADVISORY_LINKED`?

<!-- docs:section scope -->
## Scope
Odczytowa weryfikacja integralności `r6.93`, obu aneksów kolejki oraz lokalnych magazynów `.planfile` pod `/home/tom/github`. Bez importu do Planfile (`local_import: NOT_RUN`), bez zdalnej synchronizacji (`remote_sync: NOT_RUN`), bez tworzenia repozytoriów ani nadawania uprawnień. Produkcja: `HOLD`.

<!-- docs:section method -->
## Method
Zweryfikowano `file-inventory.json` (`9593/9593` SHA-256 OK), sumy SHA-256 i wewnętrzne `SHA256SUMS` obu paczek z `queue-audit/`, uruchomiono `preflight.py` (`Scope-Planfile-Queue-CoTutorial-0.1.0`), `start.sh` (`Atlas-48h-Queue-Regression-CoTutorial-0.1.0`), płytki skan `980` magazynów `.planfile` (`root` + `org/repo`, bez `.worktrees`) oraz celowane uzgodnienie `256` wpisów `CANONICAL_LINKED` w repozytoriach kanonicznych, przemianowanych i sąsiednich.

<!-- docs:section evidence -->
## Evidence
Pełne agregaty, hashe i mapowania: [JSON](atlas-r693-queue-reconciliation-readback.json). Powiązane autonomiczne dostawy z tej sesji: `semcod/fixos#354` (`a6d784d`) oraz `semcod/fixmem#39` (`96ee3e7`), obie zmergowane przez `app/ifuri-validator-agent`.

<!-- docs:section facts -->
## Facts
**Integralność i aneksy `r6.93`**
- `file-inventory.json`: `9593/9593` OK (`bad=0, missing=0`, `4db1331ab1a5…`), `PROPOSAL-CONTINUITY.json`: `dd3c64debd89…`.
- `143` zakresy, `256` zadań kanonicznych, `564` kryteria, `42` bramki, `0` formalnego odbioru.
- `386` wpisów w rejestrze propozycji: `CANONICAL_LINKED: 256`, `ADVISORY_LINKED: 105`, `CANDIDATE_RETAINED: 25` (`onitok-com`).
- `Scope-Planfile-Queue-CoTutorial` (`preflight.py`): `OBSERVATION_ONLY` (`RECONCILE_EXISTING_LOCAL_QUEUE: 359`, `VARIANT_CONFLICT_REVIEW: 2`, `REPO_CANDIDATE_REVIEW: 25`).
- `Atlas-48h-Queue-Regression-CoTutorial`: receipt CoTutorial zweryfikowany HMAC (`ok=true`, `sha256:75f89892…`), jednak zarówno sonda CoTutorial (600 s), jak i fallback `direct` (900 s) przekroczyły timeout z powodu `114` archiwów `Scope-Ecosystem-Atlas*.zip` w `Downloads` i `4–5` równoległych procesów `run_config.py`; `history_complete: false`.

**Skan lokalnych magazynów `.planfile` (`980` store'ów, `4874` pliki, `27570` ticketów, `0` nieczytelnych)**
- **`256 / 256` (`100%`) `CANONICAL_LINKED` odnaleziono lokalnie (`0` utraconych):** `243` we własnym store (w tym `tom-sapletta-com/onlydsl/od-01` → `onlyDSL` `PLF-001`), `13` w przeniesionych lub przemianowanych store'ach poniżej.
- Statusy `256` zadań kanonicznych: `DONE: 166`, `OPEN: 69`, `IN_PROGRESS: 12`, `REVIEW: 7`, `BLOCKED: 2`. Deklaracje lokalne `sync.github` (niezweryfikowane zdalnie): `82`.

| Propozycja w Atlasie (`r6.93`) | Rzeczywisty magazyn `.planfile` | Ticket | Status | `gh_ref` (lok.) |
|---|---|---|---|---|
| `onmykey/hid/hid-01` | `onmykey/hid.onmykey` | `PLF-052` | `open` | `49` |
| `onmykey/hid/hid-02` | `onmykey/hid.onmykey` | `PLF-053` | `open` | `53` |
| `oqlos/org-metadata/inv-01` | `oqlos/.github` | `PLF-001` | `open` | — |
| `onitok/onitok/on-01`..`on-voice-01` (`6`) | `onitok-com/onitok-com` | `PLF-002`..`PLF-007` | `open` | `5`..`10` |
| `heyasa/pagevm-wasm/pv-01` | `pagevm/pagevm` | `PLF-005` | `open` | `5` |
| `heyasa/pagevm-wasm/pv-02` | `pagevm/pagevm` | `PLF-006` | `open` | `6` |
| `prototypowanie/paxlet/px-01` | `dockuri/paxlet` | `PLF-21647` | `done` | `29` |
| `prototypowanie/uripot/up-01` | `uri-pot/old_uripot` | `PLF-001` | `done` | — |

- W `onitok-com/onitok-com/.planfile` nie ma duplikatów: `current.yaml` zawiera dokładnie `6` ticketów (`PLF-002`..`PLF-007`), a `history-2026-12-22.yaml` `1` (`PLF-001`).
- Jedyny `AMBIGUOUS` w skanie 361 propozycji to doradczy `prototypowanie/fabless/fbb-01` (`<workspace-root>` `PLF-44414` `done` + `prototypowanie/fabless` `PLF-014` `done`).
- Oba `VARIANT_CONFLICT_REVIEW` istnieją lokalnie: `prototypowanie/interaction-form/if-intake-policy-links-01` (`PLF-003`, `in_progress`) oraz `semcod/planfile/tc-03` (`PLF-29441`, `done`).
- W 6 największych repozytoriach z niedopasowanymi etykietami (`30` wpisów) oraz w 3 repo bez `.planfile` (`dockuri/urifront`, `dockuri/sessionflow`, `semcod/fixgpu`) wszystkie niedopasowane wpisy to `ADVISORY_LINKED` (`0` brakujących kanonicznych).
- Dla `cotutorial/cotutorial/cotutorial-md-discovery` rzeczywistym odpowiednikiem bez etykiety `dedupe:` jest `PLF-44460` (`open`, `#433` w `<workspace-root>/.planfile`); `PLF-024` (`#184`) i `PLF-36523` (`#299`) są innymi ticketami (wykluczone fałszywe pozytywy).

<!-- docs:section hypotheses -->
## Hypotheses
Większość pozornych luk między Atlasem a lokalnymi kolejkami wynika z dryfu aliasów org/repo (przeniesienia repozytoriów) oraz z mieszania propozycji `ADVISORY_LINKED` z zadaniami `CANONICAL_LINKED` w podsumowaniach zbiorczych.

<!-- docs:section limitations -->
## Limitations
- `acceptance_granted: false`, `execution_authority: false`, `production_gate: HOLD`.
- `remote_verified: false` — deklaracje `sync.github` odczytano wyłącznie lokalnie.
- Pełny 48h skan archiwów ZIP pozostał nieukończony (`history_complete: false`); należy go ponowić bez równoległego obciążenia `run_config.py`.

<!-- docs:section recommendations -->
## Recommendations
1. Dodać powyższą mapę aliasów org/repo do `r6.94` i do skanera `Atlas-48h-Queue-Regression`, aby uniknąć fałszywych zgłoszeń brakujących repozytoriów.
2. Osobno raportować pokrycie `CANONICAL_LINKED` (`256`) i propozycji `ADVISORY_LINKED` (`105`) bez automatycznego importu doradczych wpisów jako `READY`.
3. Dodać etykietę `dedupe:scope:cotutorial/cotutorial/cotutorial-md-discovery` do istniejącego `PLF-44460` (`#433`) przy najbliższej autoryzowanej synchronizacji `cotutorial/cotutorial`.
