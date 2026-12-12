# Ticket 358: release: publish planfile 0.1.129 with the ticket-357 sync changes

- **ID**: ticket-358
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-12

## Goal and scope

Release the ticket-357 sync changes to PyPI as 0.1.129.

0.1.128 was published from this ticket on 2026-12-12 without `subactor-procache`,
which five modules under `planfile/sync` import. A clean install of it fails with
`ModuleNotFoundError: No module named 'procache'`. A published version cannot be
replaced, so the owner yanks 0.1.128 and publishes 0.1.129.

`subactor-procache>=0.1.0` and `uritime-urtlog>=0.4.2` are now normal PyPI
requirements, which resolves #518, #303 and #329. `uv.lock` keeps the previous
urtlog commit through `[tool.uv.sources]`.

## Acceptance criteria

- [x] AC-01: The wheel built from this branch, installed with PyPI dependencies only
  in clean Python 3.10 and 3.13 environments, starts `planfile` and imports the sync backends.
- [x] AC-02: No published requirement of the built wheel is a direct reference.
- [ ] AC-03: 0.1.129 is on PyPI and `planfile/release-metadata.json` records it. Until
  then `test_release_metadata_matches_published_offline_snapshot` fails by design.

The runtime constant in `planfile/version_identity.py` and the qualification test belong
to the `application` workstream and change in ticket-364 (#524). Until both are merged,
`test_unified_version_identity…` and `test_distribution_qualification…` fail.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 64/100 |
| Complexity | M |
| Estimated effort | 58 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
