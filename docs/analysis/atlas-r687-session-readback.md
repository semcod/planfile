---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "atlas-r687-session-readback",
  "kind": "analysis",
  "version": 1,
  "title": "Atlas r6.85–r6.87: odczyty lokalne i zamknięcie dostaw (2026-12-31)",
  "status": "proposed",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2026-12-31",
  "updated": "2026-12-31",
  "review_after": "2027-03-31",
  "source_revision": "cc956a200febab3ae53e0fa36a2054c4fe009e0b",
  "affected_repositories": [
    "semcod/planfile",
    "twinerd/hostguard",
    "semcod/fixswap",
    "subactor/twin-bench",
    "oqllm/oqllm",
    "dockuri/urifront",
    "prototypowanie/fabless"
  ],
  "evidence": [
    "repo://docs/analysis/atlas-r687-session-readback.json",
    "repo://docs/analysis/atlas-r687-g29-fleet-audit-readback.json",
    "github://twinerd/hostguard/pull/57",
    "github://semcod/fixswap/pull/4",
    "github://subactor/twin-bench/pull/15",
    "github://oqllm/oqllm/pull/38",
    "github://twinerd/hostguard/pull/58",
    "github://dockuri/urifront/pull/5",
    "github://twinerd/hostguard/pull/59",
    "github://semcod/planfile/pull/769",
    "github://semcod/planfile/pull/768"
  ]
}
---

# Atlas r6.85–r6.87: odczyty lokalne i zamknięcie dostaw (2026-12-31)

<!-- docs:section question -->
## Question
Jaki jest stan lokalnych odczytów Atlasu `r6.85`–`r6.87`, zmergowanych dostaw oraz otwartych decyzji po sesji z 31 grudnia 2026?

<!-- docs:section scope -->
## Scope
Agregaty, identyfikatory i digesty. Bez importu do Planfile, bez alokacji 15 pozycji sprintu i bramek `G35`/`G36`, bez zmian CLI hosta i cudzych worktree. Produkcja: `HOLD`.

<!-- docs:section method -->
## Method
Zweryfikowano kopie `r6.85`–`r6.87` względem `file-inventory.json` i CoTutorial `0.13.0` (`stdoutSha256`, kontrola negatywna `HOLD`). Każde scalenie sklasyfikowano na podstawie aktora merge: `app/ifuri-validator-agent` albo `tom-sapletta-com`.

<!-- docs:section evidence -->
## Evidence
Pełne SHA-256 i szczegóły: [JSON](atlas-r687-session-readback.json) oraz [readback G29](atlas-r687-g29-fleet-audit-readback.json).

<!-- docs:section facts -->
## Facts
**Odczyty Atlasu**

| Wersja | Pliki delty | Inventory | Receipt (skrót) | Wynik |
|---|---:|---:|---|---|
| `r6.85` | — | 9231 | — | tylko odczyt (równoległa kopia) |
| `r6.86` | 1095 | 9270 | `b62210dd28d8…` | PASS, neg. HOLD |
| `r6.87` | 1134 | 9309 | `f14c319051d6…` | PASS, `stdoutSha256` 3/3, neg. HOLD |

`r6.87`: `140` zakresów, `256` zadań, `564` kryteriów, `36` bramek; izolowany fixture sprintu `FIXTURE_ONLY` (`4` sprawdzenia). `G31`: 3 okna 50 s (`W1`–`W3`), przyczynowość `UNKNOWN`. `G29`: koło `0.1.136` zgodne z PyPI, mapowanie aktywne `6/6`, `17` testów PASS. W `.planfile/sync/workspace.json` (`0600`) dopisano 9 repo (`70→79`); powiązane zgłoszenia: `PLF-26199`, `26201`, `44412`, `44413`, `44414`, `44419`, `44438`, `44453`.

**Dostawy (9 zmergowanych PR-ów)**

| Repo/PR | Ticket | Zakres | Merge | Klasyfikacja |
|---|---|---|---|---|
| `twinerd/hostguard#57` | `042` | `HST-05` | `12ba235` | `autonomous-validator-proof` |
| `semcod/fixswap#4` | `002` | `HST-03` | `b787840` | `autonomous-validator-proof` |
| `subactor/twin-bench#15` | `012` | `HST-15` | `0cb828a` | `manual-owner-override` |
| `oqllm/oqllm#38` | `031` | `HST-10` | `b1eb664` | `autonomous-validator-proof` |
| `twinerd/hostguard#58` | `043` | `G31` | `018f5fa` | `manual-owner-override` |
| `dockuri/urifront#5` | `002` | `FBB-06` | `734240e` | `autonomous-validator-proof` |
| `twinerd/hostguard#59` | `044` | indeks | `fb8f024` | `autonomous-validator-proof` |
| `semcod/planfile#769` | `498` | `goal 2.2.15` | `f5fda9f` | `manual-owner-override` |
| `semcod/planfile#768` | `497` | `G29` | `cc956a2` | `autonomous-validator-proof` |

W `urifront#5` adapter uruchomiono jawnie (`scheduled_scan: false`).

<!-- docs:section hypotheses -->
## Hypotheses
Brak nowych hipotez poza wynikami `G29` i `G31`.

<!-- docs:section limitations -->
## Limitations
- `acceptance_granted: false`, `execution_authority: false`, `production_gate: HOLD`.
- `r6.85` nie był nadpisywany; `manual-owner-override` nie stanowi dowodu niezależnego Validatora.

<!-- docs:section recommendations -->
## Recommendations
Trzy otwarte decyzje właściciela:
1. Aktualizacja wrappera CLI `planfile` na hoście z `0.1.134` do `0.1.136` (brudny główny checkout).
2. Podpięcie `hostguard memory-audit` do CLI po rozliczeniu cudzego `ticket-026`.
3. Ewentualna alokacja 15 pozycji sprintu `r6.87` i bramek `G35`/`G36`.
