---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "atlas-r669-readback",
  "kind": "analysis",
  "version": 1,
  "title": "Atlas r6.69-222927Z: readback bazy, P0-B, P1 i UR-01",
  "status": "proposed",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2026-12-29",
  "updated": "2026-12-29",
  "review_after": "2027-03-29",
  "source_revision": "cdf25914b8aa1ac2ea2cf5b8003abb096a7695ac",
  "affected_repositories": [
    "semcod/planfile",
    "semcod/nxdo",
    "uritime/urireactor",
    "wellmanifest/uriprocess"
  ],
  "evidence": [
    "repo://docs/analysis/atlas-r669-readback.json",
    "repo://docs/analysis/atlas-r669-p0b-admission-qualification.json",
    "github://uritime/urireactor/pull/119",
    "github://semcod/nxdo/pull/194",
    "github://wellmanifest/uriprocess/pull/33"
  ]
}
---

# Atlas r6.69-222927Z: readback bazy, P0-B, P1 i UR-01

<!-- docs:section question -->
## Question
Czy r6.69 odtwarza się z bazy r6.68-194633Z i co naprawdę potwierdzają próby P0-B, P1 i UR-01?

<!-- docs:section scope -->
## Scope
Dane fikcyjne, jednorazowe magazyny, brak sieci. Bez zapisu do żywej kolejki, dispatchu i zmian uprawnień. Produkcja: `HOLD`.

<!-- docs:section method -->
## Method
Porównano skróty wszystkich plików. P0-B uruchomiło prawdziwe Autonomy, Wellman i Planfile. P1 połączyło prawdziwy planner NXDO (`8716b41`) z adapterem i `Reactor.step` (`9fef082`); podstawiony był tylko model językowy. Stan PR-ów odczytano z GitHuba.

<!-- docs:section evidence -->
## Evidence
Skróty, wersje, wszystkie próby i PR-y: [JSON](atlas-r669-readback.json). Szczegóły P0-B: [osobny raport](atlas-r669-p0b-admission-qualification.md).

<!-- docs:section facts -->
## Facts
| Obszar | Wynik | Podstawa |
|---|---|---|
| Baza i delta | PASS | 8009 wpisów bazy i 8018 wpisów celu bez różnic (8019 plików z inventory); 256 zadań, 564 kryteria |
| P0-B: zgodność decyzji | PASS | 38 z 38 dokumentów, 21 kodów przyczyn |
| P0-B: bramka | FAIL | `claim` i `start` przyjmują wstrzymany ticket |
| P1: NXDO → Reactor | FAIL | 20 PASS, 1 FAIL, 1 obserwacja |
| UR-01 | HOLD | skróty dowodów zgodne; brak niezależnej decyzji i prawa zapisu |
| Prawdziwy model OQLLM | NOT_RUN | poza zakresem |
| MCP #86 | UNKNOWN | numer nie istnieje w `wellmanifest/mcp` |

**Luka P1.** Raport NXDO nie zawiera czasu obserwacji ani repozytorium. Adapter bierze je od wywołującego, więc raport sprzed 30 dni ze świeżym `observed_at` dostał `QUALIFIED` i jedną propozycję. Wyszukiwanie nie znalazło istniejącego zgłoszenia.

**Scalone nie znaczy przyjęte.** Scalone są Reactor #117–#119, NXDO #194, webpage #11, Fixmem #33, DOQL #32, Policy DSL #61 i SLM #7. Formalnie przyjęte kryteria: 0 z 564. Fixmem scalono, gdy jedna próba macOS jeszcze trwała.

**Środowisko OneDev.** Brak `tenacity` zatrzymał testy NXDO #194 przed ich zebraniem. To problem środowiska, a nie wynik testu. Osobno 240 testów NXDO przeszło lokalnie.

**Aktywni właściciele.** DOQL ticket-029 (PLF-26116) prowadzi `agent:codex`. Worktree Monag 187, 197, 198 i 200 pozostały nietknięte; 197 ma 3 niezapisane pliki.

<!-- docs:section hypotheses -->
## Hypotheses
Lukę P1 zamknie prawdopodobnie dodanie czasu i repozytorium do raportu NXDO i jego skrótu.

<!-- docs:section limitations -->
## Limitations
- Raport Reactora #117 powstał na wycofanej delcie; jego uwaga o niezgodnej bazie jest nieaktualna.
- Testy adaptera #119 używają ręcznie zbudowanego raportu, dlatego natywną próbę wykonano tutaj.
- Kod testowy pozostaje w lokalnym obszarze recovery.

<!-- docs:section recommendations -->
## Recommendations
1. **P0, Planfile:** sprawdzać dopuszczenie w `claim` i `start`.
2. **P0, właściciel:** wskazać niezależnego recenzenta UR-01 i osobno zdecydować o prawie zapisu.
3. **P1, NXDO i Reactor:** związać czas i repozytorium ze skrótem raportu.
4. **P1, Planfile:** ścisłe parsowanie JSON.
5. **P1, OneDev:** dodać `tenacity` do weryfikatora NXDO.
6. **P2:** wdrożyć kontrolę w centralnym kontenerze dopiero po punkcie 1.
