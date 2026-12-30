---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "atlas-r678-joint-qualification-readback",
  "kind": "analysis",
  "version": 1,
  "title": "Atlas r6.78: wspólna kwalifikacja i przyczyny niescalonych PR-ów",
  "status": "proposed",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2026-12-30",
  "updated": "2026-12-30",
  "review_after": "2027-03-30",
  "source_revision": "1ae95dfc5192b454ec84fa86d8825e564c8618fd",
  "affected_repositories": [
    "semcod/planfile",
    "wellmanifest/wellman",
    "cotutorial/cotutorial",
    "wellmanifest/new-project",
    "subactor/validator-agent",
    "subactor/coding-agent"
  ],
  "evidence": [
    "repo://docs/analysis/atlas-r678-joint-qualification-readback.json",
    "github://semcod/planfile/pull/703",
    "github://wellmanifest/new-project/pull/864",
    "github://subactor/validator-agent/pull/1162"
  ]
}
---

# Atlas r6.78: wspólna kwalifikacja i przyczyny niescalonych PR-ów

<!-- docs:section question -->
## Question
Czy Planfile, Wellman i CoTutorial działają razem i co zatrzymywało scalanie PR-ów?

<!-- docs:section scope -->
## Scope
Stan z 30 grudnia 2026. Bez publikacji, instalacji, zapisu do żywej kolejki i zmian uprawnień. Produkcja: `HOLD`.

<!-- docs:section method -->
## Method
Każdy pakiet zbudowano dwa razy z dokładnego commita i zainstalowano w pustym środowisku. Potem porównano decyzje i uruchomiono pełne zestawy testów.

<!-- docs:section evidence -->
## Evidence
Pełne commity, skróty, liczby testów i recenzje: [JSON](atlas-r678-joint-qualification-readback.json).

<!-- docs:section facts -->
## Facts
**Kwalifikacja commitów z tabeli: PASS**, umowa Autonomy `6655b4b`, 93 z 93 decyzji zgodnych.

| Pakiet | Commit | Skrót | Testy PASS |
|---|---|---|---:|
| Planfile 0.1.133 | `1ae95dfc` | `6292e81615b6…` | 2988 |
| Wellman 0.30.0 | `02fa2fc2` | `fd1884af3179…` | 1487 |
| CoTutorial 0.13.0 | `27d738c4` | `ac74e40d1f94…` | 1365 |

Na Pythonie 3.13 sprawdzono tylko testy startu serwera Planfile (24 PASS). Wcześniejszy PASS (89 z 89, umowa `7858d88`) obejmuje tylko swoje trzy commity. Po próbie scalono planfile#706 i wellman#267; dla nich kwalifikacja to NOT_RUN.

**Przyczyny dwóch błędów testów**
- CoTutorial: test obciążeniowy trwa 60 s na dysku i 0,7 s w pamięci.
- Planfile: test dawał 0,5 s na odpowiedź, która wymagała 0,71 s procesora. Naprawia to #703.

**Dlaczego PR-y się nie scalały**

| Przyczyna | Stan |
|---|---|
| Validator nie sprawdzał sam repozytoriów Twin | naprawione, validator-agent#1162 |
| Stare przebiegi zajmowały wspólny runner | naprawione w szablonie, new-project#862; adopcja NOT_RUN |
| Gałęzi 478 nie można usunąć zgodnie z regułami | narzędzie scalone, new-project#864; wydanie 0.20.189 w toku, użycie NOT_RUN |
| Jeden runner dla większości repozytoriów `subactor` | otwarte |
| Planfile nie wymaga wyniku OneDev | HOLD do usunięcia gałęzi 478 |

**Odbiór**
- coding-agent#571 i #572: ręczne scalenie właściciela, niezależny odbiór NOT_RUN.
- Szkice #692, #260 i #398 oznaczono jako gotowe z konta właściciela; osoba lub proces: UNKNOWN. Zatwierdził je Validator.
- D1, UR-01 i F3: HOLD. Formalnie przyjęto 0 z 564 kryteriów.

<!-- docs:section hypotheses -->
## Hypotheses
Po usunięciu gałęzi 478 `onedev/local-verify` w Planfile prawdopodobnie znów będzie zielony.

<!-- docs:section limitations -->
## Limitations
- Host był obciążony innymi programami; wartości są w JSON.
- Próba decyzji używa fikcyjnych zadań.
- Pakiet CoTutorial działa tylko na Pythonie 3.12.
- Planfile nie sprawdza, czy zgoda istnieje w rejestrze ([coding-agent#573](https://github.com/subactor/coding-agent/issues/573)).

<!-- docs:section recommendations -->
## Recommendations
Każdy punkt to osobna decyzja właściciela:

1. **Wydanie Planfile, Wellman i CoTutorial:** osobno dla każdego pakietu i tylko z commitów w tabeli.
2. **Instalacja centralna:** HOLD. Zatrzymałaby wszystkie aktywne zadania autonomiczne bez zgody.
3. **D1:** osobna zgoda na każdy plan i zakres, potem #573.
4. **Ograniczony pilot po #573:** oddzielny magazyn, jedno repozytorium, najwyżej pięć nowych zadań, powrót do 0.1.132. Stop, gdy zadanie ruszy bez ważnej zgody.
5. **Gałąź 478:** przyjąć new-project 0.20.189 w Planfile i podjąć nową decyzję.
6. **UR-01:** wskazać recenzenta i zakres zapisu.
