---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "atlas-r632-r06-r07-readback",
  "kind": "analysis",
  "version": 1,
  "title": "Atlas r6.32 R06 package metadata audit and R07 OQLLM telemetry research",
  "status": "proposed",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2026-12-28",
  "updated": "2026-12-28",
  "review_after": "2027-03-28",
  "source_revision": "90e09c76f40c63724d89a6e8ccd8dfa59e63aa8a",
  "affected_repositories": [
    "semcod/planfile"
  ],
  "evidence": [
    "repo://docs/analysis/atlas-r632-r06-r07-readback.json",
    "repo://docs/analysis/atlas-r629-s07-planfile-reconciliation.json"
  ]
}
---

# Atlas r6.32 R06 package metadata audit and R07 OQLLM telemetry research

<!-- docs:section question -->
## Question
What are the exact source, PyPI, and installed runtime versions for `planfile`, `regix`, `subactor-subllm`, `taskinity`, and `wellman` (`R06`), and which local read-only telemetry contracts already exist for `user.oqllm.com` (`R07`) without duplicating `AT-01..08`?

<!-- docs:section scope -->
## Scope
Strictly read-only metadata audit across local Git repos, public PyPI JSON endpoints, local Python runtimes, and systemd unit references (`0` `pip` commands executed, `0` PyPI logins, `0` live session reads, `0` secrets/prompts/cookies accessed).

<!-- docs:section method -->
## Method
1. Read `VERSION`, `pyproject.toml`, and latest Git tags for `planfile`, `regix`, `subactor-subllm`, `taskinity`, and `wellman`, compared against live `pypi.org/pypi/<name>/json` and `importlib.metadata` across `miniconda3`, `pyenv`, and repo `.venv`s.
2. Counted all `~/.config/systemd/user` units and drop-ins referencing `miniconda3`.
3. Verified local availability and test status of `semcod/agent-telemetry`, `oqllm/user`, `oqllm/oqllm`, `subactor/subllm`, and `twinerd/twinerd` and inspected `observation.py`.

<!-- docs:section evidence -->
## Evidence
Complete version matrices, systemd blast-radius counts, and the synthetic status-view record live in [atlas-r632-r06-r07-readback.json](atlas-r632-r06-r07-readback.json).

<!-- docs:section facts -->
## Facts
- **`planfile`**: source, tag `v0.1.132`, PyPI, `pyenv`, and **`miniconda3` are all `0.1.132`** (correcting the stale `0.1.131` report for `miniconda3`); drift remains only in `semcod/planfile/.venv` (`0.1.131`) and `uritime/urireactor/.venv` (`0.1.129`).
- **`regix` and `wellman` in `miniconda3`**: `regix` is `0.1.15` vs source/PyPI `0.1.34` (19 releases behind); `wellman` is `0.23.3` vs source/PyPI `0.29.1`.
- **`subactor-subllm` PyPI gap confirmed**: real PyPI distribution `subactor-subllm` is `1.4.2` vs source/tag `v1.14.0` (while unrelated PyPI `subllm` is `0.4.0`).
- **`miniconda3` blast radius**: **`154` systemd user units/drop-ins** reference `miniconda3` (including `uritime-urtlog-api`, `subactor-hostguard`, `faktury`, `heyasa`, `willmux`).
- **R07 local repos exist (private 404 externally)**: `semcod/agent-telemetry` (`0.1.0-dev @ 31ec071`) passes **`120 passed, 2 skipped in 0.87s`** and already defines `semcod.agent-telemetry/observation/v1` with fail-closed `count(value) -> int | None` (`UNKNOWN`) semantics; `oqllm/user` (`9d1a37b`), `oqllm/oqllm` (`a79557a`), `subactor/subllm` (`8dd08cb`), and `twinerd/twinerd` (`7e55b8f`) are all cloned locally.

<!-- docs:section hypotheses -->
## Hypotheses
Reusing `semcod/agent-telemetry` (`semcod.agent-telemetry/observation/v1`) as the read-only observation feed for `oqllm/user` prevents duplicating `AT-01..08` while preserving fail-closed `UNKNOWN` quota reporting and local-only secret isolation.

<!-- docs:section limitations -->
## Limitations
- No `pip` upgrades, PyPI Trusted Publisher changes, or live private session probes were executed (`NOT_RUN`).
- Official subscription quota endpoints vary by provider and must remain `UNKNOWN` whenever no authorized official counter exists.

<!-- docs:section recommendations -->
## Recommendations
1. **R06**: Keep `miniconda3` untouched until upgrades (`regix 0.1.34`, `wellman 0.29.1`) are qualified in an isolated staging environment; leave `subactor-subllm` PyPI Trusted Publisher to the account owner.
2. **R07**: Reuse `semcod/agent-telemetry` (`observation/v1`) for the static synthetic `user.oqllm.com` status view before reading any single authorized isolated session.
