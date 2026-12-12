# Ticket 364: align runtime version constant and availability test with the release 0.1.129

- **ID**: ticket-364
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-12

## Goal and scope

The application half of the 0.1.129 release (#524); ticket-358 (#517) holds the
version files and dependencies. Set `RUNTIME_VERSION_CONSTANT` to 0.1.129 and
update the qualification test: procache is a normal PyPI requirement again, so it
no longer blocks distribution.

Add a test that refuses a published direct reference and a missing
`subactor-procache` requirement while `planfile` imports procache. 0.1.128 was
published without it and cannot start after a clean install.

## Acceptance criteria

- [x] AC-01: Together with ticket-358 the full suite passes, except
  `test_release_metadata_matches_published_offline_snapshot`, which waits for
  0.1.129 on PyPI.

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
| Estimated effort | 51 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
