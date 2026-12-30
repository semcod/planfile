---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "atlas-r669-joint-release-qualification",
  "kind": "analysis",
  "version": 1,
  "title": "Atlas r6.69: wspólna kwalifikacja trzech wydań",
  "status": "proposed",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2026-12-30",
  "updated": "2026-12-30",
  "review_after": "2027-03-30",
  "source_revision": "1c008e7556908030cbea1a39280291af0ba665dd",
  "affected_repositories": [
    "semcod/planfile",
    "wellmanifest/wellman",
    "cotutorial/cotutorial",
    "wellmanifest/autonomy"
  ],
  "evidence": [
    "repo://docs/analysis/atlas-r669-joint-release-qualification.json",
    "repo://docs/analysis/atlas-r669-release-and-admission-readback.md",
    "github://semcod/planfile/pull/692",
    "github://wellmanifest/wellman/pull/260",
    "github://cotutorial/cotutorial/pull/398",
    "github://wellmanifest/autonomy/pull/57",
    "github://semcod/planfile/issues/694",
    "github://wellmanifest/wellman/issues/262"
  ]
}
---

# Atlas r6.69: wspólna kwalifikacja trzech wydań

<!-- docs:section question -->
## Question
Czy Planfile 0.1.133, Wellman 0.30.0 i CoTutorial 0.13.0 działają razem i można je wydać?

<!-- docs:section scope -->
## Scope
Stan z 30 grudnia 2026. Pakiety próbne, jednorazowe magazyny, bez publikacji i instalacji na hoście. Produkcja: `HOLD`.

<!-- docs:section method -->
## Method
Trzy pakiety zbudowano z wypchniętych commitów i zainstalowano razem w pustym środowisku Python 3.12. Pliki pakietów porównano z commitami. Uruchomiono pełne zestawy testów, 41 dokumentów dopuszczenia, próby `claim` i `start` oraz CoTutorial sterowany przez Wellmana.

<!-- docs:section evidence -->
## Evidence
Pełne skróty, commity i wyniki: [JSON](atlas-r669-joint-release-qualification.json).

<!-- docs:section facts -->
## Facts
**Wynik wspólny: HOLD.** Pakiety działają razem, ale Planfile i Wellman stosują poprzedni kontrakt dopuszczania.

| Pakiet | Commit | SHA-256 pakietu | Testy |
|---|---|---|---|
| Planfile 0.1.133 | `8502bf0` | `a2efe4e6…` | 2876 PASS, 22 pominięte, 6 FAIL wyjaśnionych niżej |
| Wellman 0.30.0 | `cfd8648` | `bbdeb5d1…` | PASS po powtórzeniu 4 plików poza repozytorium Git |
| CoTutorial 0.13.0 | `58b5da0` | `3d5f3e19…` | 1359 PASS, 2 FAIL; z odświeżoną projekcją 1361 PASS |

| Próba wspólna | Wynik |
|---|---|
| Instalacja razem i zgodność zależności | PASS |
| `claim` i `start` wstrzymanego zadania, także przez API | PASS, odmowa |
| Kontrakt `25f7295`, wbudowany w pakiety | PASS, 38 z 38 dokumentów JSON |
| Wellman uruchamia CoTutorial | PASS dla repozytorium zgodnego i niezgodnego |
| Kontrakt `08d37aa`, scalony podczas próby | FAIL |

**Zmiana kontraktu.** [Autonomy #57](https://github.com/wellmanifest/autonomy/pull/57) scalono o 07:19 UTC. Pakiety nadal dopuszczają zadanie z odwołaną zgodą, z kryterium `TBD` albo z nieznanym polem. Nowy kontrakt je wstrzymuje lub odrzuca. Zgłoszenia: [planfile#694](https://github.com/semcod/planfile/issues/694) i [wellman#262](https://github.com/wellmanifest/wellman/issues/262).

**Sześć porażek Planfile.** Jedna to ten sam rozjazd kontraktu. Pięć testów `serve` wymaga `signal.pidfd_send_signal`, którego nie ma Python 3.12 z `uv`; na Pythonie 3.13 hosta przechodzą.

**CoTutorial.** Projekcja manifestu i `dockuri.json` należą do różnych strumieni. Rozwiązuje to [cotutorial#399](https://github.com/cotutorial/cotutorial/pull/399).

<!-- docs:section hypotheses -->
## Hypotheses
Po przyjęciu nowego kontraktu więcej z 592 wstrzymanych zadań dostanie wyraźny powód, ale żadne nie zostanie dopuszczone samo.

<!-- docs:section limitations -->
## Limitations
- Pakiet CoTutorial zawiera ścieżkę budowania, więc jego skrót zmienia się z katalogiem. Pozostałe dwa budują się powtarzalnie.
- Skróty dotyczą pakietów próbnych. Po zmianie kodu trzeba je zbudować i sprawdzić ponownie.
- UR-01 i 592 zadania pozostają otwarte. Formalnie przyjęto 0 z 564 kryteriów.

<!-- docs:section recommendations -->
## Recommendations
1. **Planfile i Wellman:** przyjąć kontrakt `08d37aa` w obu pakietach przed wydaniem.
2. **CoTutorial:** po scaleniu #399 dodać projekcję do #398.
3. **Wszystkie:** powtórzyć tę próbę na nowych commitach, a potem przedstawić wydanie właścicielowi.
