# Ticket 449: Advertise the native priority receipt API contract

- **ID**: ticket-449
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-27

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION covers the operator's request to continue
Scope Atlas r6.13 lane B. Ticket 448 added keyed priority receipts but left
feature discovery and the response schema implicit. Allow clients to verify
the capability on the service they are about to call. Document both response
shapes without changing their runtime serialization. This scope covers
discovery and the API contract only. The released package, target admission
and PHP integration remain separate.

## Acceptance criteria

- [x] AC-01: Health and OpenAPI declare the same versioned capability.
- [x] AC-02: The conditional route describes both the existing ticket response
  and the keyed priority receipt, with its native revision and replay flag.
- [x] AC-03: Contract tests validate actual responses and show that the
  capability can be detected through read-only service discovery.

## Verification

The discovery test failed on the base commit and passed after the change.
All 108 selected tests passed, including keyed writes, unkeyed responses,
read-only standby, events and version identity. A separate read of the
published 0.1.131 package found neither the capability nor the request field.
Use discovery on the exact service before attempting a keyed write.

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
