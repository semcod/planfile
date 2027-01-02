# Ticket 580: Propose planfile 0.1.143

- **ID**: ticket-580
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-02

## Goal and scope

Propose Planfile `0.1.143` (version bump only, mirroring `ticket-571` / PR `#876`). The changes merged on `main` since `v0.1.142` (`95aac06`) are:

- `#877` record the switch of the central API to `0.1.141`
- `#880` normalize status aliases before single and bulk ticket updates
- `#881` align `deployment.json` to verified `0.1.142` release metadata
- `#882` separate inbound sync and index repair phases
- `#883` add `store_identity` + `ticket_id` contract and cross-store transition receipts
- `#884` report installed versions and install the host command (`planfile.host_cli`)
- `#886` read empty intake exports and support DevOS JSON reports
- `#885` expose `store_identity` in `/health` and read-only `POST /store-identity/transition-preflight` (cache-neutral)

The published version on record moves to `0.1.142` (latest live on PyPI). Explicit non-goals: no PyPI publishing and no live central API or workspace store changes in this PR.

## Acceptance criteria

- [x] AC-01: Every release version source reports `0.1.143` and `published.version` records `0.1.142`.
- [x] AC-02: `uv lock --check --offline`, OneDev `check-planfile.py --check-inputs`, version/release/feature tests, `governance-check.sh`, and `wellman check` pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 52/100 |
| Complexity | M |
| Estimated effort | 56 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
