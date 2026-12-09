# Ticket 353: Expose delivery-plan preflight and materialize in the Planfile CLI

- **ID**: ticket-353
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-09

## Goal and scope

Delivery-plan support existed only as a library (`DeliveryPlanRepository`,
`preflight_delivery_plan_payload`, `CompiledWorkPlanV1/V2`,
`DeliveryPlanBundleV1`) while `python -m planfile --help` exposed no delivery
surface at all (REF-087-05 in the REF-087 ecosystem handoff). This ticket adds a
thin CLI projection and no new planning semantics.

Allowed implementation scope:
- `planfile/cli/groups/delivery/**` — new `preflight`, `materialize`, `show` commands
- `planfile/cli/extra_commands.py` — group registration
- `tests/test_cli_delivery_plan.py` — CLI contract tests

Serialization decision: registration goes through `extra_commands.py`, not
`planfile/cli/commands.py`, because `ticket-286` (IN_PROGRESS since 2026-11-17)
reserves `planfile/cli/commands.py` and work-start admission refused the overlap
with `GOV-WORK-START-001`. Moving the registration into `commands.py` is a
follow-up once `ticket-286` is retired; behaviour is identical because
`add_extra_commands` runs inside the same `_build_app`.

## Acceptance criteria

- [x] AC-01: `planfile delivery --help` lists `preflight`, `materialize`, `show`.
- [x] AC-02: `preflight` classifies a native compiled plan, an import envelope or an unsupported schema and reports `ok`/`materialize_allowed`/`errors` without initializing a store.
- [x] AC-03: invalid input fails closed with exit code 1 and a stable code; cyclic candidates yield `delivery_plan_validation_failed`, an `autodo.planfile-import/v1` envelope yields `delivery_plan_import_envelope_not_native`.
- [x] AC-04: `materialize` is a dry-run unless `--apply`; `--apply` requires an existing store (`delivery_plan_store_missing`) and then delegates to `Planfile.materialize_delivery_plan`.
- [x] AC-05: `show` reads persisted state only; an unknown plan id yields `delivery_plan_state_missing`.
- [x] AC-06: JSON goes to plain stdout (machine-parseable); text mode keeps field names, including `materialize_allowed` (`test_preflight_text_format_keeps_field_names`).

## Verification evidence

- `python -m pytest tests/test_cli_delivery_plan.py -q` — 9 passed
- `python -m pytest tests/test_cli_help.py tests/test_cli_json_output.py tests/test_delivery_plan.py -q` — 16 passed
- `python -m planfile delivery --help` — `preflight`, `materialize`, `show`
- governance gate on both runs — `GOV-PASS: passed (0 errors, 0 warnings)`

## Not claimed

The commands add no planning or authority semantics: they do not allocate
unrelated tickets, do not sync, and do not execute. `preflight` on a v1 plan does
not re-verify the trusted target policy (upstream behaviour: v2 and bundle only),
and this ticket does not change that.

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
