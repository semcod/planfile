---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "atlas-r669-release-and-admission-readback",
  "kind": "analysis",
  "version": 1,
  "title": "Atlas r6.69: propozycje wydań, OneDev i dopuszczanie zadań",
  "status": "proposed",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2026-12-30",
  "updated": "2026-12-30",
  "review_after": "2027-03-30",
  "source_revision": "55e918deb6a199ac6e4262090d960f826257abde",
  "affected_repositories": [
    "semcod/planfile",
    "wellmanifest/wellman",
    "cotutorial/cotutorial",
    "subactor/onedev-agent",
    "wellmanifest/autonomy"
  ],
  "evidence": [
    "repo://docs/analysis/atlas-r669-release-and-admission-readback.json",
    "repo://docs/analysis/atlas-r669-f1-f4-readback.md",
    "github://semcod/planfile/pull/692",
    "github://wellmanifest/wellman/pull/260",
    "github://cotutorial/cotutorial/pull/398",
    "github://subactor/coding-agent/pull/565"
  ]
}
---

# Atlas r6.69: propozycje wydań, OneDev i dopuszczanie zadań

<!-- docs:section question -->
## Question
Jakie wersje działają, co jest gotowe do wydania i co blokuje wdrożenie kontroli dopuszczenia?

<!-- docs:section scope -->
## Scope
Stan z 30 grudnia 2026, około 00:45 CET. Bez publikacji, instalacji, zapisu do żywej kolejki i zmian uprawnień. Produkcja: `HOLD`.

<!-- docs:section method -->
## Method
Odczytano zainstalowane pakiety, PR-y i zgłoszenia. Pakiety próbne zbudowano z zatwierdzonych commitów i zainstalowano w pustych środowiskach. P0-B i P1 powtórzono na scalonym kodzie.

<!-- docs:section evidence -->
## Evidence
Commity, skróty pakietów i stany PR-ów: [JSON](atlas-r669-release-and-admission-readback.json). F1–F4 opisuje [osobny raport](atlas-r669-f1-f4-readback.md).

<!-- docs:section facts -->
## Facts
| Obszar | Stan | Podstawa |
|---|---|---|
| F1/F2 | PASS | `581352f`: `claim`, `start` i powtórzony klucz są odrzucane |
| P1: NXDO → Reactor | PASS | 30 przypadków, 0 FAIL, 1 obserwacja; wspólny wzorzec w obu repozytoriach |
| F3: centralny Planfile | FAIL | 0.1.132 z `dc26c4e`, bez kontroli |
| F3: pierwszy Wellman w PATH | FAIL | 0.29.1 bez polecenia `intake` |
| F4 | HOLD | [autonomy#56](https://github.com/wellmanifest/autonomy/issues/56) czeka na decyzję właściciela |
| Zadania bez dopuszczenia | 592 z 592 | migawka 29 grudnia, 23:11 UTC; 587 w bieżącym sprincie |
| UR-01 | HOLD | brak recenzenta i prawa zapisu |
| Fixmem #34 | scalone | 6 z 6 schematów wyjścia zamkniętych |

**Propozycje wydań (szkice).**

| Pakiet | Wersja | Kwalifikacja |
|---|---|---|
| Planfile | 0.1.133 | instalacja PASS; 2844 testy PASS, 48 przerwanych przez wspólny katalog tymczasowy, ich pliki osobno PASS |
| Wellman | 0.30.0 | instalacja PASS; 1419 PASS, 44 FAIL z Planfile 0.1.132 |
| CoTutorial | 0.13.0 | instalacja PASS; 2 testy FAIL do czasu odświeżenia projekcji manifestu |

**Zależność między wydaniami.** Eksport w Wellmanie przyjmuje tylko Planfile 0.1.126, 0.1.127 i 0.1.129 ([wellman#259](https://github.com/wellmanifest/wellman/issues/259)). Pakiety nie zapisują commita źródłowego; wskazuje go opis PR-a.

**OneDev.** Tickety 1192, 1292 i 1300 zajmują limit, ale mają zwolnione dzierżawy i nie mają PR-ów. Zatrzymały je głównie testy wrażliwe na głęboki katalog tymczasowy, który tworzy przypięty Wellman. Poprawka testów [onedev-agent#1504](https://github.com/subactor/onedev-agent/pull/1504) jest otwarta. 1292 ma też własny błąd. Właścicielowi zaproponowano odroczenie 1192; decyzji brak.

<!-- docs:section hypotheses -->
## Hypotheses
Po scaleniu #1504 i naprawie dwóch zależności na hoście (`subactor-procache`, `npm`) 1300 prawdopodobnie przejdzie bez zmian w swoim kodzie.

<!-- docs:section limitations -->
## Limitations
- Klasyfikację zadań i diagnozę wykonawcy wykonały inne sesje; tutaj ich nie powtarzano.
- Źródło zainstalowanego CoTutorial 0.12.0 jest nieznane.
- Scalone PR-y nie oznaczają odbioru: formalnie przyjęto 0 z 564 kryteriów.

<!-- docs:section recommendations -->
## Recommendations
1. **Autonomy:** rozstrzygnąć F4 i to, kiedy zakres zadania jest wymagany.
2. **Coding Agent:** poprawić przyjmowanie zadań. **OneDev:** scalić #1504 i naprawić zależności na hoście.
3. **Wellman:** zakwalifikować nowe wersje Planfile przed wydaniem 0.30.0.
4. **Planfile:** wydać 0.1.133, ale nie wdrażać centralnie, dopóki 592 zadania nie mają planu przejścia.
5. **CoTutorial:** po scaleniu numeru odświeżyć projekcję manifestu osobnym ticketem.
6. **Właściciel:** wskazać recenzenta UR-01 i zakres zapisu.
