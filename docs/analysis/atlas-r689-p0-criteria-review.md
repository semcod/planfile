---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "atlas-r689-p0-criteria-review",
  "kind": "analysis",
  "version": 1,
  "title": "Atlas r6.89: dowody dla 21 kryteriów Planfile i UriBus",
  "status": "proposed",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2026-12-31",
  "updated": "2026-12-31",
  "review_after": "2027-03-31",
  "source_revision": "6a754d30a8e93274caba3921cc1b198f6b082f66",
  "affected_repositories": [
    "semcod/planfile",
    "uritime/uribus",
    "taskinity/api",
    "uritime/urtlog"
  ],
  "evidence": [
    "repo://docs/analysis/atlas-r689-p0-criteria-review.json"
  ]
}
---

# Atlas r6.89: dowody dla 21 kryteriów Planfile i UriBus

<!-- docs:section question -->
## Question
Które z 21 kryteriów zadań `semcod/planfile/tc-03` i `uritime/uribus/tc-06` mają już dowód, a czego brakuje do odbioru?

<!-- docs:section scope -->
## Scope
Atlas `r6.89-20261231-102144Z`: 14 kryteriów Planfile i 7 kryteriów UriBus. **To nie jest formalny odbiór.** Wszystkie kryteria pozostają niezakwalifikowane, a produkcja ma stan HOLD. Kod się nie zmienił.

<!-- docs:section method -->
## Method
Treść kryteriów porównano z kodem i testami na dokładnych wersjach: Planfile `6a754d30`, UriBus `9dbb44c0`, URTLog `20da9a3`, bramka PHP `taskinity/api` `37d43ac`. Zachowania, których testy nie rozstrzygają, sprawdzono w pustych, tymczasowych magazynach. Ruch zdarzeń policzono z lokalnego dziennika, tylko z odczytu.

<!-- docs:section evidence -->
## Evidence
Uruchomione testy przeszły: 458 w Planfile, 270 w UriBus (8 pominiętych), 113 wybranych w URTLog oraz test ticketów bramki PHP. Pełne identyfikatory kryteriów i oceny: [JSON](atlas-r689-p0-criteria-review.json).

<!-- docs:section facts -->
## Facts
| Ocena | Liczba |
|---|---:|
| Potwierdzone lokalnie | 5 |
| Częściowe | 10 |
| Brak dowodu | 3 |
| Sprzeczne z kodem | 3 |

„Potwierdzone lokalnie” znaczy, że testy pokrywają kryterium na podanej wersji. Nie potwierdza to działania usługi docelowej.

**Najważniejsze ustalenia**
1. Ticket z wymaganym dowodem można zamknąć przez `PATCH /tickets/{id}` ze `status=done`. Odpowiedź to 200, choć `/done` i `/complete` zwracają 409.
2. Import nie wykrywa niejednoznaczności. Z dwóch otwartych ticketów z tym samym kluczem wybiera starszy i nie zgłasza konfliktu.
3. Import tworzy drugi ticket obok starszego bez klucza oraz po zamknięciu pierwszego. Zwalnianie klucza po zamknięciu jest zamierzone i ma własny test, więc kryterium wymaga tu doprecyzowania.
4. Bramka PHP nie zapisuje ticketów z plików sprintu, a kryterium tego wymaga.

### Planfile
| Kryterium | Ocena | Co jest | Czego brakuje lub co się nie zgadza |
|---|---|---|---|
| Brak dowodu blokuje zamknięcie | Sprzeczne z kodem | `/done` i `/complete` odmawiają bez potwierdzenia (409). | `PATCH` ze `status=done` zamyka ten sam ticket bez dowodu. `/complete` przyjmuje też potwierdzenie wpisane przez samego wykonawcę. |
| Podgląd importu i brak duplikatów | Częściowe | Testy cykli, zależności między magazynami i nieaktualnej rewizji. Jest osobne porównanie trójstronne tylko do odczytu. | Import dodaje drugi ticket obok starszego bez klucza oraz po zamknięciu pierwszego. Podgląd `admit` podaje tylko identyfikatory propozycji. |
| Zachowany status, zakres i wykonawca | Potwierdzone lokalnie | Testy potwierdzeń zmiany priorytetu, deduplikacji i kontroli wersji. Nie powstała nowa kolejka. | Odczyt na docelowej usłudze. |
| Właściciel i jedno przypisanie przed importem | Częściowe | Błędny wpis odrzuca cały zestaw. Grafy z cyklem są odrzucane. | `TicketProposalV1` nie ma pola właściciela ani repozytorium, a niejednoznaczne dopasowanie nie jest wstrzymywane. |
| Konflikt zamiast automatycznego wyboru | Sprzeczne z kodem | Ten sam numer w dwóch magazynach jest rozróżniany. | Przy dwóch otwartych ticketach z tym samym kluczem import bez ostrzeżenia wybiera starszy. |
| Świeża instalacja i zgodność z PHP | Częściowe | Paczka 0.1.136 jest identyczna z tagiem (231 plików). | PHP liczy rewizje liczbą, Python czasem. Usługa centralna ma wersję 0.1.132 i nie podaje źródła. |
| Zgodność dzienników PHP i Pythona | Brak dowodu | Każda strona ma własne testy. | Nie ma wspólnego testu obu magazynów. |
| Zapis z PHP do obu formatów | Sprzeczne z kodem | Własne tickety PHP przyjmują zapis raz, a nieaktualny odrzucają z `revision_conflict`. | Ticket z pliku sprintu zwraca w PHP `ticket_read_only`, czyli wynik wykluczony przez kryterium. Potwierdza to test bramki. |
| Rewizja a strefy czasowe | Częściowe | Testy stref, dokładności i cofniętego zegara w obu układach YAML. | Odbiór bramki PHP i pakietu na docelowej usłudze. |
| Odczyt na prawdziwym magazynie | Częściowe | Testy odrzucenia starej rewizji i bezpiecznego powtórzenia. | Odczyt po operacji na prawdziwym magazynie. Duplikaty jak w kryterium o podglądzie importu. |
| Jeden dowód po powtórzeniu i restarcie | Potwierdzone lokalnie | Testy ponownego otwarcia magazynu i równoległych powtórzeń dają jeden wpis. | Zakaz edycji cudzego worktree to zasada pracy, nie test pakietu. |
| Dwóch odbiorców przy awarii odczytu | Częściowe | Coding Agent ponawia odczyt z ograniczonym losowym opóźnieniem. | Nie wskazano drugiego odbiorcy ani wspólnej próby powrotu po awarii. |
| Unikalny pakiet z dokładnego źródła | Częściowe | Suma i zawartość paczki 0.1.136 sprawdzone. Powtórzenie klucza daje ten sam skutek. | Test, że po odpowiedzi 503 zachowany jest i kursor, i zakres. |
| Chroniony odczyt właściciela | Brak dowodu | — | Niezależne potwierdzenie z docelowej usługi. |

### UriBus
| Kryterium | Ocena | Co jest | Czego brakuje lub co się nie zgadza |
|---|---|---|---|
| Dokładny zakres i źródło | Potwierdzone lokalnie | Obce zakresy są pomijane, rekordy zmienione odrzucane, a widok dowodów nie nadaje uprawnień. | Tożsamość nadawcy nie jest uwierzytelniana. Dokumentacja mówi o tym wprost. |
| Powtórzenia i stronicowanie ponad 1000 zdarzeń | Potwierdzone lokalnie | Test 1500 zdarzeń w stronach z przerwaniem pracy. Błędna rewizja nie zamyka luki, a sekrety są odrzucane. | Odczyt na prawdziwym strumieniu planu. |
| Wymiana procesu z sumą instalacji | Brak dowodu | — | Potwierdzenie wymiany i jedno pełne zdarzenie od nadawcy do skutku. |
| Stare zdarzenie nie podnosi dowodu | Potwierdzone lokalnie | Dowód sprzed ostatniej zmiany się nie liczy. Testy trwałego dziennika URTLog też przechodzą. | Próba na działającym dzienniku. |
| Trwała kolejność i brak sygnału życia | Częściowe | Testy trwałej kolejności i ochrony przed duplikatami. | W kodzie UriBus i URTLog nie znaleziono reguły: brak sygnału życia oznacza stan nieznany. |
| Pomiar ruchu przez 24 godziny | Częściowe | 80 068 zdarzeń w 16,7 godziny, bez powtórzonych identyfikatorów. Rozmiar p50 2,3 KB, p95 2,9 KB. | Dziennik obejmuje mniej niż 24 godziny. Opóźnienie p95 zmierzono tylko w teście syntetycznym. |
| Pakiet UriBus z dokładnego źródła | Częściowe | Paczki 0.2.0 i 0.3.0 mają zgodne sumy i są identyczne z tagami. | Wersja 0.3.1 z `main` nie jest opublikowana. Nie sprawdzono instalacji od zera, uwierzytelnienia transportu ani restartu. |

<!-- docs:section hypotheses -->
## Hypotheses
Obejście przez `PATCH` prawdopodobnie dotyczy też usługi centralnej 0.1.132. Nie sprawdzono tego, bo próba zmieniłaby prawdziwy ticket.

<!-- docs:section limitations -->
## Limitations
- Nie wykonano zapisu w usłudze centralnej ani w bramce PHP na serwerze.
- Podgląd `proposal reconcile` wstrzymał próbę z dwoma dopasowaniami, ale podał powód `SNAPSHOT_INCOMPLETE`, taki sam jak dla ticketu bez klucza. Próba nie rozstrzyga, czy rozpoznaje konflikt przy pełnych danych.
- W dzienniku 22 694 z 80 068 zdarzeń miało czas wcześniejszy niż któreś z poprzednich. Nie sprawdzono, z jakich źródeł pochodzą.
- „Nie znaleziono” oznacza przeszukanie kodu podanych wersji, bez innych repozytoriów.

<!-- docs:section recommendations -->
## Recommendations
1. Naprawić w Planfile zamykanie przez `PATCH`: ten sam wymóg dowodu co w `/complete`.
2. Zgłaszać konflikt, gdy klucz pasuje do więcej niż jednego otwartego ticketu.
3. Właściciel decyduje, czy bramka PHP ma zapisywać tickety z plików sprintu. Jeśli nie, kryterium trzeba zmienić.
4. Zmierzyć pełne 24 godziny ruchu, zanim dziennik zostanie skrócony.
