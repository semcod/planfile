---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "atlas-r635-k03-k04-runtime-and-telemetry-readback",
  "kind": "analysis",
  "version": 1,
  "title": "Atlas r6.35 K03 runtime usage observation and K04 synthetic agent-telemetry qualification",
  "status": "proposed",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2026-12-28",
  "updated": "2026-12-28",
  "review_after": "2027-03-28",
  "source_revision": "974e16de2dbc9afe7d791cb6981441f4f53495df",
  "affected_repositories": [
    "semcod/planfile"
  ],
  "evidence": [
    "repo://docs/analysis/atlas-r635-k03-k04-runtime-and-telemetry-readback.json",
    "repo://docs/analysis/atlas-r632-r06-r07-readback.md",
    "repo://docs/analysis/atlas-r632-r06-r07-readback.json"
  ]
}
---

# Atlas r6.35 K03 runtime usage observation and K04 synthetic agent-telemetry qualification

<!-- docs:section question -->
## Question
Which exact Python environments and installed versions of `planfile`, `regix`, `wellman`, and `subactor-subllm` are actively referenced by live systemd user units (`K03`), and does `semcod/agent-telemetry @ 31ec071` safely enforce fail-closed `UNKNOWN`, redaction, and `authority="none"` on purely synthetic inputs (`K04`)?

<!-- docs:section scope -->
## Scope
Strictly read-only observation anchored to `semcod/planfile @ 974e16de2dbc9afe7d791cb6981441f4f53495df` and `semcod/agent-telemetry @ 31ec071`. Zero `pip` or `uv` upgrades, zero systemd changes, zero real agent sessions/prompts/cookies/secrets read, and zero interference with `uritime/urireactor` (`ticket-051` / `K06`). `execution_authority: false`, `auto_import: false`, production `HOLD`.

<!-- docs:section method -->
## Method
1. Inspected binary shebangs for `/home/tom/.local/bin/{planfile,regix,wellman}`, queried `importlib.metadata.version()` across `/usr/bin/python3`, `miniconda3`, `uv` tools, and repo `.venv`s, and checked `systemctl --user is-active` for the referencing units/timers.
2. Ran `semcod/agent-telemetry` test suites under both base `python3` (`-rs`) and project `.venv/bin/python` to explain the 2 skipped tests.
3. Executed synthetic-only `UrtLogStore` + `Journal` + `panel.read()` + `advice.about_limits()` + `advice.about_budget()` checks in a temporary directory with sentinel `SECRET_*` strings.

<!-- docs:section evidence -->
## Evidence
Exact versions, active systemd unit mappings, test summaries, and synthetic JSON outputs are recorded in [atlas-r635-k03-k04-runtime-and-telemetry-readback.json](atlas-r635-k03-k04-runtime-and-telemetry-readback.json).

<!-- docs:section facts -->
## Facts
- **`K03` active binary & consumer drift (observation only, 0 upgrades)**:
  - `/home/tom/.local/bin/planfile` resolves to `miniconda3` (**`0.1.132`**) and backs `onedev-agent-planfile-sync.timer` (`active`), `twinerd-planfile-sync.timer` (`active`), and `c2004-koru-autonomous.service` (`active`, drop-in override `KORU_PLANFILE_CMD`).
  - `planfile-fleet-sync.timer` (`active`) and `planfile-platform-github-sync.timer` (`active`) invoke `semcod/planfile/.venv/bin/planfile` (**`0.1.131`**), while `urireactor/.venv` holds **`0.1.129`**.
  - `/home/tom/.local/bin/regix` resolves to `/usr/bin/python3` (**`0.1.15`**); `miniconda3` also has **`0.1.15`** (vs source/PyPI `0.1.34`).
  - `/home/tom/.local/bin/wellman` resolves to `uv` tools (**`0.29.1`**), while `miniconda3` has **`0.23.3`** and active `heyasa.service` (`heyasa/.venv`) has **`0.21.0`**.
  - `subactor-subllm` is **`1.14.0`** in `miniconda3` and `heyasa/.venv`, whereas active `koru-lane-*` and `oqllm-subllm-speech.service` units pin immutable `PYTHONPATH` release trees (`5a084da2...`, `5d0bab58...`).
- **`K04` `semcod/agent-telemetry @ 31ec071` test parity**:
  - Base `python3 -m pytest -q -rs`: **`120 passed, 2 skipped in 1.08s`** (`tests/test_journal.py:15` and `tests/test_panel.py:12` skip solely because `urtlog` is absent in base `miniconda3`).
  - Project `.venv/bin/python -m pytest -q`: **`171 passed in 6.86s`** (`0` skipped, `urtlog` present).
- **`K04` synthetic qualification**:
  - `panel.read()` returns `synth-lab` (`state="idle"`, `evidence="live"`, `total_tokens=42`) alongside `synth-lab-stale` (`state="unknown"`, `evidence="historical"`, `total_tokens=null`) with **`SECRET_*` redaction verified clean**.
  - `count()` fails closed to `None` for `"bad"`, `-1`, and `True`, returning `42` only for non-negative `int`.
  - All `6/6` `about_limits()` cases (`continue`, `save`, `ask_person`, `old_observation`, `use_unknown`, `permission_unknown`) and `3/3` `about_budget()` cases (`continue`, `estimate_over_budget`, `estimate_incomplete`) return **`authority="none"`**.

<!-- docs:section hypotheses -->
## Hypotheses
Separating CLI tool installs (`uv` tools for `wellman`, repo `.venv`s for `planfile`, immutable `PYTHONPATH` release trees for `subllm`) from `miniconda3` limits blast radius, so any future version alignment should target explicit unit-scoped environments rather than global `miniconda3`.

<!-- docs:section limitations -->
## Limitations
- No package upgrades, unit restarts, or PyPI changes were performed (`NOT_RUN`).
- No real Codex/agent sessions, official provider quota APIs, or billing feeds were probed (`NOT_RUN`).
- `uritime/urireactor` (`K06`, `ticket-051`) is actively owned by another writer and was intentionally left untouched.

<!-- docs:section recommendations -->
## Recommendations
1. Keep global `miniconda3` untouched until an owner-approved per-unit migration plan covers the drifted `.venv`s (`planfile-fleet-sync`, `planfile-platform-github-sync`, `heyasa.service`, `regix`).
2. Reuse `semcod/agent-telemetry`'s `observation/v1` and `advice/v1` (`authority="none"`) contracts directly in its `.venv` with `urtlog` for any future read-only quota/session view, without duplicating `AT-01..08`.
