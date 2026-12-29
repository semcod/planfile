---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "atlas-r669-f1-f4-readback",
  "kind": "analysis",
  "version": 1,
  "title": "Atlas r6.69: F1–F4, zgodność instalacji i miejsce na dysku",
  "status": "proposed",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2026-12-30",
  "updated": "2026-12-30",
  "review_after": "2027-03-30",
  "source_revision": "581352fe25b8f77db1baa323555750fb78499f31",
  "affected_repositories": [
    "semcod/planfile",
    "wellmanifest/autonomy",
    "wellmanifest/wellman",
    "semcod/apifit"
  ],
  "evidence": [
    "repo://docs/analysis/atlas-r669-f1-f4-readback.json",
    "repo://tests/test_autonomous_admission_gate.py",
    "github://semcod/planfile/pull/690",
    "github://wellmanifest/autonomy/issues/56"
  ]
}
---

# Atlas r6.69: F1–F4, zgodność instalacji i miejsce na dysku

<!-- docs:section question -->
## Question
Co jest naprawione po r6.69, co działa w zainstalowanych wersjach i jak bezpiecznie je zaktualizować?

<!-- docs:section scope -->
## Scope
Bez wdrożenia, usuwania plików i zapisu do centralnej kolejki. UR-01 i produkcja: `HOLD`.

<!-- docs:section method -->
## Method
Pełne testy i próbę P0-B wykonano na jednorazowych magazynach. Instalacje porównano ze źródłem przez skrót wszystkich plików `.py`. Powrót do starej wersji sprawdzono na magazynie zapisanym przez nową.

<!-- docs:section evidence -->
## Evidence
Pełne skróty i liczby: [JSON](atlas-r669-f1-f4-readback.json).

<!-- docs:section facts -->
## Facts
| Punkt | Stan |
|---|---|
| Baza i delta | PASS: 8009 i 8018 wpisów, 0 różnic, sprawdzone niezależnie drugi raz |
| F1: `claim` i `start` wstrzymanego ticketu | Naprawione w #690, niewdrożone |
| F2: ścisły JSON | Naprawione w #690, niewdrożone |
| F3: zgodność instalacji | Propozycja poniżej |
| F4: schemat i checker | Czeka na decyzję właściciela Autonomy (#56) |
| Testy Planfile | 2892 PASS, 12 pominiętych |
| Próba P0-B | 12 PASS, 0 FAIL, 2 obserwacje |

PR #690 scaliło konto właściciela, a nie Validator. `onedev/local-verify` nie przeszedł z powodu `PLANFILE_DEPENDENCY_PIN_MISMATCH`.

### F3: zainstalowane wersje
| Miejsce | Podaje wersję | Odpowiada źródłu | Kontrola intake |
|---|---|---|---|
| Planfile, kontener centralny | 0.1.132 | `dc26c4ea` | nie |
| Planfile, CLI hosta (editable) | 0.1.132 | bieżący główny checkout | tak |
| Planfile, pyenv 3.12 | 0.1.132 | pakiet z PyPI | nie sprawdzono |
| Wellman, pierwszy w PATH (uv) | 0.29.1 | `dc019c5` | nie |
| Wellman, miniconda (editable) | 0.29.1 | `ab422c3` | tak |
| CoTutorial | 0.12.0 | nieustalone; żadne z 25 ostatnich scaleń | nie dotyczy |

Ten sam numer oznacza różny kod: Planfile `0.1.132` i Wellman `0.29.1` istnieją z kontrolą i bez niej. CLI Planfile na hoście przejmie #690 zaraz po aktualizacji głównego checkoutu, bez osobnego wdrożenia.

### Skutek dla kolejki
587 z 1620 aktywnych ticketów (36%) to zadania autonomiczne bez dopuszczenia. Żadne aktywne zadanie nie ma dopuszczenia. Po wdrożeniu `claim` i `start` tych 587 zadań zostaną odrzucone.

### Powrót do starej wersji
- Stara wersja odczytuje magazyn i zachowuje treść intake.
- Gdy zapisze notatkę, usuwa z ticketu zapis dopuszczenia. Nowa wersja musi go potem wyliczyć ponownie.
- Stara wersja znowu pozwala na `claim` wstrzymanego ticketu.

### F4: wspólny zbiór testowy
| Schemat | Checker | Dokumenty |
|---|---|---|
| poprawny | dopuszcza | 5 |
| poprawny | wstrzymuje | 9: reguły możliwości i ścieżek, których schemat nie wyraża |
| niepoprawny | wstrzymuje | 21 |
| niepoprawny | dopuszcza | 3: brak `schema`, alias `ticket_id`, nieznane pole |

Trzy dodatkowe próby checker też dopuścił: dwa sprzeczne ID, `scope` razem z `allowedPaths: ["**"]` oraz literówkę `forbidenPaths`. Literówka po cichu usuwa zakaz zapisu.

### ApiFit jako warstwa zgodności
Obecny ApiFit wystarcza do pilotażu, bez nowego systemu. Na 10 syntetycznych dokumentach zmapował dwa znane aliasy i dokument kanoniczny, a 7 wstrzymał. Nie było błędnego dopuszczenia. Jedno wstrzymanie było niepotrzebne: ApiFit nie obsługuje `oneOf`, więc nie przyjął poprawnego obiektu `scope`. Propozycje modelu d1-2B: `NOT_RUN`, bo 8 z 8 zapytań przekroczyło limit 12 s.

### Miejsce na dysku
Wolne 36 GB z 1,9 TB. Niczego nie usunięto.

| Kandydat | Rozmiar | Ocena |
|---|---:|---|
| 5 środowisk Pythona w `wronai/llm` i `wronai/teLLMe` | 22 GB | najlepszy: poza Gitem, nieużywane, z 2025 i marca 2026; `teLLMe` nie ma pliku zależności do odtworzenia |
| 22 katalogi `*-generated` w recovery `wellmanifest/sorust` | 22 GB | głównie cache testów, ale to obszar dowodów; potrzebna zgoda właściciela |
| 46 obrazów `fabless/intake` bez kontenera | ok. 4 GB | sprawdzić, które są potrzebne do cofnięcia wersji |
| Kosz, cache `uv` i `pip` | ok. 2 GB | kosz przejrzeć przed opróżnieniem |

Docker podaje 68 GB do odzyskania, ale 60 obrazów bez kontenera i znalezionego odwołania zajmuje na wyłączność tylko 5,9 GB. `docker image prune -a` jest niebezpieczne: usunęłoby obraz gościa bramki Fixmem.

Wykluczone, bo są używane lub mogą zawierać dane kont: `willmux/sites` (40 GB), JetBrains Toolbox (30 GB), `gitive-isolated` (39 GB), maszyny Twinerd (18 GB), `llm-account-hub` (19 GB), sesje Codex i obrazy OneDev.

### Stare gałęzie Fixmem
`ticket/002-audit-safety-hardening` (PR #1) i `ticket/003-destructive-cleanup-guards` (PR #2) są scalone i mają 0 własnych commitów. Przez nie codzienna kontrola gałęzi jest czerwona. Usunięcie czeka na decyzję właściciela.

<!-- docs:section hypotheses -->
## Hypotheses
Większość z 587 zadań powstała prawdopodobnie przed wprowadzeniem intake. Potwierdzi to osobna klasyfikacja.

<!-- docs:section limitations -->
## Limitations
- Lista odwołań do obrazów pochodzi z przeszukania konfiguracji i kontenerów; odwołanie w innym miejscu mogło zostać pominięte.
- Największych katalogów `semcod`, `subactor` i `maskservice` nie zmierzono w limicie czasu.
- Próba powrotu użyła dwóch ticketów, a nie kopii centralnej kolejki.

<!-- docs:section recommendations -->
## Recommendations
1. **Wersje:** wydać Planfile i Wellman z nowymi numerami, bo obecne są niejednoznaczne.
2. **Backlog:** sklasyfikować 587 zadań i uzgodnić plan przejścia przed wdrożeniem. Nie uzupełniać zgód automatycznie.
3. **Planfile centralny:** zbudować obraz z dokładnego commita i sprawdzić go na kopii wolumenu. Potem zrobić kopię wolumenu i podmienić kontener, zachowując stary.
4. **Powrót:** uruchomić obraz `sha256:138637196b0f…` na bieżącym wolumenie. Kopię przywracać tylko przy uszkodzeniu danych, bo cofnęłaby nowe zadania. Wstrzymać dispatch, bo stara wersja nie ma bramki.
5. **Wellman:** zainstalować przez `uv tool` z dokładnego commita. Powrót: ta sama komenda z `dc019c5`.
6. **F4:** schemat jako jedyna definicja struktury, checker ją egzekwuje, a oba przechodzą wspólny zbiór testów.
7. **ApiFit:** pozostawić w trybie doradczym. Aliasy mapować przed checkerem i tylko z zatwierdzonej listy; uprawnień, skutków i odbioru nie mapować nigdy.
