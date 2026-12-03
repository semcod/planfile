# Ticket 343: Add deployment.json with autoupdate automation policy

- **ID**: ticket-343
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-03
- **Session authorization**: SESSION_EXECUTION_AUTHORIZATION (owner directed sequential autonomous-update adoption per `wellmanifest/deployment` on 2026-12-03)

## Goal and scope

Add `deployment.json` (`wellmanifest.deployment/v1` with Validator-attested
`auto-update-pull` policy triggered by `validator-merge-receipt`) and register
`"deployment.json"` under `coordination.workstreams.governance.ownedPaths` in
`.governance/manifest.json`.

## Acceptance criteria

- [x] AC-01: `wellman.deployment_check.inspect_deployment(Path("."))` returns `valid=True` with 0 findings.
- [x] AC-02: `./project/governance-check.sh --actor agent` and `wellman check` pass with 0 errors.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
