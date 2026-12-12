---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "agent-execution-provenance",
  "kind": "analysis",
  "version": 1,
  "title": "Pochodzenie wykonania i zależności zadań Planfile",
  "status": "proposed",
  "owner": "semcod/planfile",
  "created": "2026-12-12",
  "updated": "2026-12-12",
  "review_after": "2027-01-12",
  "source_revision": "e7a76d8668691ec8087e85b5f80ccf92a2676d10",
  "affected_repositories": ["semcod/planfile"],
  "evidence": [
    "https://github.com/semcod/planfile/pull/517",
    "https://github.com/semcod/planfile/issues/518",
    "https://github.com/semcod/planfile/issues/303",
    "https://pypi.org/project/planfile/0.1.128/",
    "https://github.com/subactor/validator-agent/pull/989",
    "https://github.com/subactor/onedev-agent/issues/1346",
    "https://github.com/subactor/onedev-agent/pull/1347"
  ]
}
---

# Pochodzenie wykonania i zależności zadań Planfile

<!-- docs:section question -->
## Pytanie

Który model i harness wykonały próbę, jaki miała stopień trudności, jaką
decyzję podjęto i które tickety lub eskalacje z niej wynikły?

<!-- docs:section scope -->
## Zakres

Zapis prób Planfile, powiązania między repozytoriami i projekcja obserwacji
w UriBus. Analiza obejmuje epizody z wydania Planfile i publikacji Validatora.

<!-- docs:section method -->
## Metoda

Porównano dostępny zapis rozmowy z przypiętym commitem PR, importami,
metadanymi PyPI, stanami kontroli i decyzją o scaleniu oraz listą tras
działającego UriBus. Zdarzenie opisujące decyzję powinno zawierać odnośnik
do dowodu, jego skrót oraz identyfikator obserwacji, która decyzję poprzedziła.

<!-- docs:section evidence -->
## Dowody

| Zdarzenie | Weryfikacja |
|---|---|
| Usunięcie zależności wydania | Rewizje `8da13c6` i `43f7c15` w PR #517 pozostawiały pięć importujących modułów. Późniejsze `01c0655` dodaje `subactor-procache` do grupy deweloperskiej. [PR #517](https://github.com/semcod/planfile/pull/517) |
| Skutek w opublikowanej paczce | Issue #518 dokumentuje wcześniejsze odrzucenie bezpośredniego URL-a. Opublikowane 0.1.128 nie deklaruje `subactor-procache`. Po czystej instalacji `planfile --help` kończy się `ModuleNotFoundError: No module named 'procache'`. Istniejące #303 śledzi kontrakt dystrybucji. [Issue #518](https://github.com/semcod/planfile/issues/518) · [Issue #303](https://github.com/semcod/planfile/issues/303) · [Planfile 0.1.128](https://pypi.org/project/planfile/0.1.128/) |
| Odrzucenie przez OneDev i scalenie | #989 ma nieudaną kontrolę OneDev i merge właściciela `cc44072e`. #1346 wiąże błąd z zaufaniem do pakietu dokumentacji, obejmując również #985. Poprawkę scalono w #1347. Stan wdrożenia wymaga odczytu z wykonawcy. [PR #989](https://github.com/subactor/validator-agent/pull/989) · [Issue #1346](https://github.com/subactor/onedev-agent/issues/1346) · [PR #1347](https://github.com/subactor/onedev-agent/pull/1347) |
| Korekta diagnozy | Raport po weryfikacji podaje 14 PR-ów Dependabota oraz błąd umiejscowienia dokumentacji w mcp #60. [Raport Validatora](https://github.com/subactor/validator-agent/blob/cc44072e3e48b2bb8818839c1fb1394bba7c5874/docs/analysis/publication-blocker-triage.md) |

<!-- docs:section facts -->
## Ustalenia

- `hardness` przechowuje zaplanowaną złożoność `XS/S/M/L`. Każda próba ma
  własne `run_id` i `session_id` oraz opcjonalne powiązanie z przejęciem zadania.
  `runtime` ma jawne pola na harness, jego wersję, dostawcę, model zamówiony,
  model zaobserwowany i `reasoning_effort`. Brak pomiaru pozostaje pusty.
- `POST /tickets/{id}/execution-events` zapisuje plany, obserwacje modelu,
  decyzje, wyniki, odnośniki do logów i powiązane tickety. `caused_by` wskazuje
  poprzednie zdarzenie. `source.run_origin` można zapisać atomowo przy tworzeniu
  ticketu. Relacje pochodzenia nie zmieniają kolejki ani krawędzi `blocked_by`.
- `PLANFILE_URIBUS_URL` wybiera wspólny transport. UriBus zwraca `plan_event_id`
  i `log_event_id`. Odpowiedź `pending` oznacza, że należy ponowić identyczną
  obserwację z tym samym `event_id`. URN i SHA-256 wskazują prywatny artefakt
  zawierający plan lub log. Rozmowa, prompt i treść logu pozostają w źródle.
- Test z izolowanym serwerem URTLog `8e73cb0` potwierdził jeden wpis i tę samą
  parę `PLAN/LOG` przy ponowieniu. Wydanie PyPI 0.4.2 nie ma trasy
  `proc://uribus/sensor/publish`. Działający lokalnie UriBus ogłasza tę trasę.
- Wynik czystej instalacji Planfile 0.1.128 zapisano w działającym UriBus.
  Potwierdzenie wykonania ma identyfikator `uribus-log-f32d65ab3ff849f4`.
  Obserwacja zawiera skróty SHA-256 paczki i logu oraz odnośnik do issue #303.
- Pierwszy adapter rejestruje wykonania Coding Agent po ustawieniu
  `PLANFILE_EXECUTION_EVENTS=1`. Zapisuje żądany model Codex lub AGY oraz model
  zwrócony przez SubLLM, gdy dostępny. Kopie artefaktów i komunikaty do ponowienia
  są w `.subactor/recovery/planfile-execution-events/<run_id>/` repozytorium celu.

<!-- docs:section hypotheses -->
## Hipotezy

Wpływ harnessu da się oszacować na tych samych zadaniach i bazach, z tym samym
modelem, wysiłkiem i klasą trudności. Porównanie powinno raportować odsetek
niezależnie zweryfikowanych realizacji, czas i liczbę ponowień, nowych
zależności oraz potwierdzonych korekt diagnozy wraz z licznością próby.

<!-- docs:section limitations -->
## Ograniczenia

Stan Git i PR pozwala zweryfikować skutki. W tym incydencie nie ujawnia wersji
harnessu, efektywnego modelu ani pochodzenia logu dla każdego zdarzenia. Wpis
`livePids: []` i deklaracja autora są osobnymi obserwacjami. Przejęcie lease
wymaga również obserwacji aktywności, jawnego właściciela oraz potwierdzenia
przekazania. Dane z tej historii nie rozstrzygają porównania OpenCode i Cline.

<!-- docs:section recommendations -->
## Następne kroki

Po wdrożeniu endpointu włączyć adapter Coding Agent i odczytać identyfikatory
rzeczywistej pary `PLAN/LOG`. Przyjąć ten sam format w Cline, OpenCode i
  Claude Code. Wpiąć zapis relacji w operację tworzenia zależności i odczytywać
niezależne potwierdzenia OneDev, Validatora i publikacji, zanim te wyniki
posłużą do porównania harnessów.
