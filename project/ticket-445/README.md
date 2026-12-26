# Ticket 445: Bump planfile to 0.1.130 for PyPI release

- **ID**: ticket-445
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-26

## Goal and scope

Bump `planfile` package version metadata from `0.1.129` to `0.1.130` (`VERSION`, `pyproject.toml`, `planfile/version_identity.py`, `planfile/release-metadata.json`, `uv.lock`) with zero runtime behavior changes, matching the published PyPI release (`https://pypi.org/project/planfile/0.1.130/`).

## Acceptance criteria

- [x] AC-01: `VERSION`, `pyproject.toml`, `planfile/version_identity.py`, `planfile/release-metadata.json`, and `uv.lock` all declare `0.1.130`.
- [x] AC-02: `planfile-0.1.130-py3-none-any.whl` and `planfile-0.1.130.tar.gz` pass `twine check`, install cleanly in an isolated Python 3.13 venv (`procache==0.2.0`), upload to PyPI, and pass online `python3 planfile/release_availability.py`.
- [x] AC-03: `./project/governance-check.sh` and version/release tests pass (`40 passed in 8.61s`).

## Verification evidence

- Published URL: `https://pypi.org/project/planfile/0.1.130/`
- `planfile-0.1.130-py3-none-any.whl` SHA-256: `462eee74e0e26e05b01f197e8a57a2467c4a23205a936406c1abd5826be0e4e3`
- `planfile-0.1.130.tar.gz` SHA-256: `ceb9073bc35d3e2fc005b2a4925d012a40ee639a1e3a58c9efe21efcef7e17b3`
- Online check: `python3 planfile/release_availability.py` -> `ok: true`, `source_version == runtime_version_constant == published_version == "0.1.130"`.
- Clean venv smoke install (CPython 3.13.12): `imported planfile: 0.1.130`, `planfile --help` succeeded.
- Source base commit: `6b5a04770b160b195d7b6f90a5b5c709320bdba7` (all 5 `main` workflows green).
- CoTutorial receipt: `.subactor/recovery/pypi-0-1-130/receipt.json` (`digestMatches=True`, `schemaMatches=True`).
