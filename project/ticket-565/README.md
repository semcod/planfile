# Ticket 565: Prepare a ticket index beside the store and install it

- **ID**: ticket-565
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2027-01-01

## Goal and scope

The ticket index for a new version can be built before the switch and put in place atomically, so that the central queue does not wait for a full rebuild after an upgrade.

## Acceptance criteria

- [x] AC-01: planfile storage index-prepare --output FILE builds the index in a separate file and changes neither the tickets nor the active index.
- [x] AC-02: index-install FILE refuses a file with another schema version or projection revision, a damaged file, and an active index that another process has open.
- [x] AC-03: The previous index stays under a path that the command prints, and the replacement is atomic.
- [x] AC-04: After the installation the normal catch-up needs no full rebuild, and the content equals that of a full rebuild except for the row order.
- [x] AC-05: When the difference is too large, the command says that a full rebuild will follow.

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
| Estimated effort | 54 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
