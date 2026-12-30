# Ticket 475: Prepare planfile 0.1.133 release metadata

- **ID**: ticket-475
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-29

## Goal and scope

The number 0.1.132 is on PyPI and in the central container, but `main` has different code under the same number. This proposal gives the current code its own number. It adds the admission check for autonomous tickets (#688, #690), the acceptance readback (#681 to #687) and the read-only proposal reconcile (#677 to #680). The recorded published version changes from 0.1.131 to 0.1.132, which PyPI serves since 2026-12-27.

Preparation only: no upload, no tag and no installation. The owner decides about publishing.

## Acceptance criteria

- [x] AC-01: Every version source says 0.1.133, and the dependencies are unchanged.

## Release record

| | |
| --- | --- |
| Version | 0.1.133 (PyPI and the central container have 0.1.132 from `dc26c4e`) |
| Source of the code | `main` `1c008e7`; qualified commit `8502bf0` |
| Dependencies | unchanged since 0.1.132: typer, rich, pydantic, pydantic-settings, PyYAML, requests, httpx, filelock, python-dotenv, PyGithub, procache >=0.2.0 |
| Trial wheel | `planfile-0.1.133-py3-none-any.whl`, SHA-256 `a2efe4e66f59447bea4f628157e97ca57c72c67c5c409416b28031b8ac640300`, same digest in two builds, not published |
| Clean installation | PASS on Python 3.12; the intake module is present |
| Full suite | 2876 passed, 22 skipped, 6 failed. Five need `signal.pidfd_send_signal`, which this Python 3.12 build lacks, and pass on Python 3.13. One is the contract change below |
| Admission check (P0-B) | PASS on `581352f` for claim, start and duplicate keys |

Open before publishing or installing:

- Installing it in the central store stops claim and start for all 592 active autonomous tickets.
- It uses the admission contract from before wellmanifest/autonomy#57 and admits tickets with revoked consent: https://github.com/semcod/planfile/issues/694
- `onedev/local-verify` has failed on recent pull requests of this repository.

The wheel does not contain its source commit. This table is the record until the build adds one. A published wheel must be built again from the merge commit.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 60/100 |
| Complexity | L |
| Estimated effort | 64 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
