---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "atlas-r687-g29-fleet-audit-readback",
  "kind": "analysis",
  "version": 1,
  "title": "Atlas r6.87 G29: odczyt native fleet-audit na Planfile 0.1.136",
  "status": "proposed",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2026-12-31",
  "updated": "2026-12-31",
  "review_after": "2027-03-31",
  "source_revision": "e8815138c5b30c482353f792277f9556a3cf1d89",
  "affected_repositories": [
    "semcod/planfile"
  ],
  "evidence": [
    "repo://docs/analysis/atlas-r687-g29-fleet-audit-readback.json",
    "github://semcod/planfile/pull/734",
    "github://semcod/planfile/pull/765",
    "github://semcod/planfile/issues/763"
  ]
}
---

# Atlas r6.87 G29: odczyt native fleet-audit na Planfile 0.1.136

<!-- docs:section question -->
## Question
Czy natywna komenda `planfile sync fleet-audit` z wydania PyPI `0.1.136` działa wyłącznie w trybie odczytu i poprawnie mapuje aktywne zgłoszenia do repozytoriów docelowych?

<!-- docs:section scope -->
## Scope
Stan z 31 grudnia 2026 (`PLF-26199`, `G29`, `#763`). Bez aktualizacji lokalnego wrappera CLI, bez zapisu do magazynów i bez komunikacji z GitHubem. Produkcja: `HOLD`.

<!-- docs:section method -->
## Method
Pobrano `planfile-0.1.136-py3-none-any.whl` do izolowanego venv i porównano SHA-256 koła z PyPI oraz `fleet_audit.py` z tagiem `v0.1.136`. Uruchomiono `sync fleet-audit ~/github` (wariant `--summary` i pełny) z `NO_AUTOUPDATE=1`, sprawdzając SHA-256 plików w `.planfile/` przed i po. Testy jednostkowe uruchomiono w tym samym venv.

<!-- docs:section evidence -->
## Evidence
Pełne digesty, agregaty, limity i wyniki per-ticket (bez tytułów i opisów): [JSON](atlas-r687-g29-fleet-audit-readback.json).

<!-- docs:section facts -->
## Facts
- **Integralność artefaktu:** SHA-256 koła (`29fd1f8567d5…`) zgodny z PyPI; SHA-256 `fleet_audit.py` (`9aa8723b61db…`) zgodny z tagiem `v0.1.136`.
- **Tryb read-only:** `status=OBSERVATION_ONLY`, `remote_reads=0`, `remote_writes=0`, `execution_allowed=false`. Pliki główne `.planfile/` bez zmian (`3/3`, `changed=[]`).
- **Agregaty (`~/github`, `depth=5`, `max_directories=50000`):** `1099` magazynów, `50000` odwiedzonych katalogów, `scan_complete_within_declared_bounds=false`; `4832` aktywnych rekordów (`2850` `explicit_integration`, `1980` `missing_integration`, `2` `other_integration`, `111` `store_ticket_repository_conflict`, `5` `ticket_repository_conflict`).
- **Testy jednostkowe:** `tests/test_fleet_scope_continuity.py` → **17 passed** (`1.00 s`, Python `3.13.7`, `pytest 9.2.0`).

| ID | Oczekiwane repo | Wykryte repo | Status integracji | Issue | Stan |
|---|---|---|---|---:|---|
| `PLF-26199` | `semcod/planfile` | `semcod/planfile` | `explicit_integration` | 763 | `open` (OK) |
| `PLF-26201` | `twinerd/hostguard` | `twinerd/hostguard` | `explicit_integration` | 55 | `open` (OK) |
| `PLF-44412` | `prototypowanie/fabless` | `prototypowanie/fabless` | `explicit_integration` | 95 | `open` (OK) |
| `PLF-44414` | `prototypowanie/fabless` | `prototypowanie/fabless` | `explicit_integration` | 96 | `open` (OK) |
| `PLF-44413` | `semcod/fixswap` | `semcod/fixswap` | `explicit_integration` | 3 | `open` (OK) |
| `PLF-44419` | `dockuri/urifront` | — | — | — | `done` (pominięte) |
| `PLF-44438` | `subactor/twin-bench` | — | — | — | `done` (pominięte) |
| `PLF-44453` | `oqllm/oqllm` | `oqllm/oqllm` | `explicit_integration` | 39 | `open` (OK) |

Aktywne zgłoszenia mapują się w **6/6**; dwa pozostałe mają status `done` i trafiają do `inactive_or_unknown_status`.

<!-- docs:section hypotheses -->
## Hypotheses
Podniesienie `--max-directories` pozwoliłoby domknąć skanowanie poza progiem `50000` katalogów.

<!-- docs:section limitations -->
## Limitations
- Skan osiągnął limit `50000` katalogów (`10329` granic głębokości, `29` nieczytelnych katalogów).
- Wszelkie referencje mają `UNVERIFIED_REMOTE` — nie wykonano odczytu zdalnego.
- Lokalny wrapper CLI hosta nadal uruchamia `0.1.134` (`100b7e7`, brudny checkout główny).

<!-- docs:section recommendations -->
## Recommendations
Aktualizacja głównego checkoutu i wrappera CLI hosta do `0.1.136` pozostaje decyzją właściciela. Produkcja i synchronizacja pozostają na `HOLD`.
