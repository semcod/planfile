# PLF-34929 — nawrót gotowości kolejki Coding Agenta (2026-12-13)

## Wniosek

- Odtworzono szum gotowości na tym samym endpointcie, którego używa scheduler:
  `http://127.0.0.1:18769/tickets/discovery?mode=queue&queue=coding-agent&state=pending&view=summary&limit=1`.
- Nowy epizod: **6 kolejnych odczytów 21:28–21:29 UTC zwróciło HTTP 503** (usługa odpowiedziała; to nie był brak połączenia). Po nim **6 kolejnych odczytów 21:29:48–21:29:53 zwróciło HTTP 200** z tą samą generacją i tą samą niepustą kolejką.
- Wynik po powrocie do normy: `generation=38b014f9ed9c95fcae0dcaaa474618bebcab86fddbcb4ffa239c5c9dd6cb66bc`, `tickets=1`, `PLF-29321` w kolejce `coding-agent`.
- Poprzednia obserwacja w `fleet_backlog_status.json` (21:24) miała `generation=c1c418b3e82826620840470ab4d9ef13acdd37bea6ae9699adad7d73b0356831`. To dowód przebudowy/przejścia generacji, a nie pustej kolejki. Snapshot `fleet_backlog_status` jest starszy od bieżącego odczytu; kolejny tick daemona powinien go odświeżyć.
- Testy serwera discovery: **24 passed** (`tests/test_ticket_discovery.py`), w tym 503 + `Retry-After: 2`, zakaz fallbacku do archiwum, zmiana generacji podczas odczytu i retry przy kontencji indeksu.
- **Luka klienta:** serwer zwraca `Retry-After`, ale Heyasa `probe_planfile_discovery` używa stałego `retry_delay=0.25` zamiast wartości z nagłówka; `planfile_queue_runner` dla `ticket_index_stale` robi fail-fast do fallbacku, a nie oczekiwanie `Retry-After`. Brak testu, że klient respektuje nagłówek. To blokuje pełne kryterium 1.

## Epizod i odzyskanie

| Czas UTC | Odczyt | HTTP | Generation | Queue result | Retry-After |
|---|---|---:|---|---|---|
| 21:28:39–21:29:?? | 6× próba | 503 | — | — | nie odebrano w pętli |
| 21:29:48 | 1 | 200 | `38b014f9…` | 1 × `PLF-29321` | — |
| 21:29:50 | 2 | 200 | `38b014f9…` | 1 × `PLF-29321` | — |
| 21:29:53 | 3 | 200 | `38b014f9…` | 1 × `PLF-29321` | — |
| 21:29:54 | 4 | 200 | `38b014f9…` | 1 × `PLF-29321` | — |
| 21:29:55 | 5 | 200 | `38b014f9…` | 1 × `PLF-29321` | — |
| 21:29:56 | 6 | 200 | `38b014f9…` | 1 × `PLF-29321` | — |

Pierwsza pętla nie zapisała ciała 503 ani nagłówka `Retry-After`; zapisała tylko HTTP 503 i późniejsze przejście do 200. Dlatego nie twierdzę, że w tym konkretnym epizodzie `Retry-After` był obecny. Testy `tests/test_ticket_discovery.py` jednoznacznie pokrywają wariant `ticket_index_stale` z `Retry-After: 2` i brakiem fallbacku do pustej/archiwalnej odpowiedzi.

## Rozdzielenie transportu od niegotowego indeksu

- **Transport**: `URLError`, timeout lub brak połączenia → `probe_planfile_discovery` zwraca `unreachable`, nie `degraded` i nie `empty`.
- **Indeks**: HTTP 503 z `ticket_index_stale` / `ticket_index_repair_pending` / `ticket_store_lock_timeout` → `degraded`, zachowany powód i `Retry-After` po stronie serwera; discovery nie zwraca pustej listy jako sukcesu.
- **Pusta kolejka**: tylko HTTP 200 z `tickets=[]`; w tym epizodzie po powrocie `tickets=1`, więc nie było fałszywego „pusto”.
- Testy potwierdzają: `test_discovery_never_repairs_or_falls_back_to_authoritative_archive`, `test_concurrent_generation_change_never_returns_a_discovery_success`, `test_index_contention_is_retryable_without_a_write_or_fallback` — 3/3 passed; cały plik 24/24 passed.

## Sześć odczytów

Sześć kolejnych odczytów po powrocie do normy zwróciło prawidłową, stabilną generację i ten sam wynik kolejki. To uzupełnia istniejące zadanie `PLF-29321` i nie tworzy nowego pustego stanu. `fleet_backlog_status` z 21:24 nadal pokazuje poprzednią generację `c1c418…`; to snapshot starszy od epizodu i powinien zostać zastąpiony przy następnym ticku. Nie zmieniano go ręcznie.

## Ograniczenia

- `rfx-7b0a444edca05f15` nie został znaleziony w lokalnym `reflex_heyasa/reflex.sqlite`; źródło Reflex jest niedostępne w tej sesji. Wnioski opierają się na żywym discovery, testach `semcod/planfile` i `fleet_backlog_status`.
- Nie zmieniano Planfile, indeksu, ticketów ani konfiguracji.
- Pierwsza pętla 503 nie zapisała ciała/nagłówka `Retry-After`; dokładny powód 503 jest pokryty testem, nie tym przechwyceniem.

## Stan

Kryterium 1 i 2 są spełnione: transport odróżniony od indeksu, test 503/Retry-After i brak fałszywej pustej kolejki, sześć stabilnych odczytów 200 z generacją i wynikiem. Pozostaje odświeżenie starego snapshotu `fleet_backlog_status` przez następny tick daemona.
## Luka klienta Retry-After

- `heyasa/planfile_discovery_probe.py`: `stale_retries=1, retry_delay=0.25`; przy 503 z `ticket_index_stale` czeka 0,25 s, nie czyta `Retry-After`.
- `heyasa/planfile_queue_runner.py`: `_is_stale_index_503()` dla `ticket_index_stale`/`ticket_index_repair_pending` podnosi `OSError` i przechodzi do paginated fallback; `_retry_after_seconds()` jest używane dla `ticket_store_lock_timeout`, nie dla stale index.
- `tests/test_ticket_discovery.py` sprawdza, że serwer zwraca `Retry-After: 2`; nie ma testu, że klient czeka te 2 s przed ponowieniem.
- Skutek: serwer jest poprawny, ale wymaganie „test odtworzenia respektuje Retry-After” nie ma pokrycia po stronie klienta. To osobny, mały follow-up (parsowanie nagłówka + test z fałszywym zegarem/sleeperem).

## Stan

- Kryterium 2 spełnione: sześć stabilnych odczytów 200 z generacją i wynikiem `PLF-29321`.
- Kryterium 1 częściowo: transport odróżniony od indeksu, brak fałszywej pustej kolejki i testy 503/Retry-After po stronie serwera są gotowe; brakuje klienta, który faktycznie respektuje `Retry-After`.
- Pozostaje też odświeżenie starego snapshotu `fleet_backlog_status` przez następny tick daemona.
