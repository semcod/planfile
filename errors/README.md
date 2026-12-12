# Error catalog — semcod/planfile

This catalog exists because the adopted standard set requires one
(`wellmanifest/logs`, level S5, see `.governance/standard-requirements.json` and
`GOV-LOGS-MISSING`). It records, honestly, what this repository emits **today**.

## Status: no product error codes

`planfile` does not define a numeric error vocabulary. A search of the package for
codes of the shape `AAA-000` (`grep -rhoE '"[A-Z]+-[A-Z]+-[0-9]{3}"' planfile/`)
returns nothing, so there is no code to write a runbook for. Inventing codes here
would create a vocabulary nobody raises, and a runbook nobody can follow.

| Layer | How a failure surfaces | Stable identifier |
| --- | --- | --- |
| CLI command | Python exception from the command body, non-zero exit status | exception type and message |
| Store / sync write | exception, then rollback of the local store | exception type and message |
| Governance gate and hooks | deterministic finding printed by `wellman` | `GOV-*` codes owned by `wellmanifest/new-project` and friends, not by this repository |
| External GitHub call | provider error propagated with the request context | GitHub API status and message |

Consequence: the operator triages a failure by its **message and exit status**,
not by a catalog code. That is deliberate — a code that never appears in a log is
worse than no code.

## Adding the first code

When this repository starts emitting a code, do all of it in one ticket:

1. Pick a namespace that is **not** in the reserved list of the pinned logs
   contract (`reservedErrorNamespaces`), e.g. `PLANFILE-STORE-001`.
2. Emit it exactly once per failure site, with the message carrying the context
   (ticket id, path, rule) — never with secrets.
3. Write `errors/PLANFILE-STORE-001.md`: symptom, cause, deterministic
   remediation, and what evidence to collect before escalating.
4. Add `errors/catalog.v1.json` (`wellmanifest.logs/adopter-error-catalog/v1`):
   `namespace`, `errorsDirectory`, `diagnosticCodes`, and `contractSha256` of the
   pinned contract.
5. Validate with the standard's own tool:

   ```bash
   python3 standard/logs_check.py error-adoption --root . --catalog errors/catalog.v1.json
   ```

   (`standard/` and `contracts/logs.contract.v0.5.json` come from the
   `wellmanifest/logs` package; adopting them is a separate, pinned adoption, not
   something this ticket may improvise.)

## Why `catalog.v1.json` is not committed yet

The validator reads the contract bundle from the adopting repository
(`contracts/logs.contract.v0.5.json`) and refuses a catalog whose
`contractSha256` does not match it. Shipping a catalog without that pinned
contract would either fail the validator or, worse, pass while pinning nothing.
The catalog is therefore introduced together with the first real code, in the
ticket that also adopts the contract bundle.
