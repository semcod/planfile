# Sync an enrolled Planfile workspace with GitHub

Use the [optional requirements](workspace-github/requirements.txt) from the
same Planfile revision to install the tested experimental URIReactor policy.
The two hashes cover the wheel and source archive. Install the GitHub CLI
separately and check the active account with `gh auth status`.

```sh
python -m pip install planfile
python -m pip install --require-hashes -r docs/workspace-github/requirements.txt
python -m planfile.sync.workspace --help
python -m planfile.sync.workspace "$ROOT"
```

Set `ROOT` to the directory containing the central `.planfile` store.
The last command reads GitHub and previews actions without changing tickets
or issues. Check the counts and resolve alerts before applying changes.
Installation alone does not enroll a workspace or start a timer.

## Enrollment

Use a previously verified `.planfile/sync/workspace.json` owned by the operator
with mode 0600. Keep it outside version control. The worker expects these fields.

| Field | Verified value |
| --- | --- |
| `schema` | `planfile.workspace-github/v1` |
| `account` | Numeric GitHub user ID of the operator |
| `fallback` | Private coordination repository in `owner/name` form |
| `repositories` | Map from each approved repository name, including the fallback, to its numeric `id` and boolean `private` flag |
| `store` | `SyncState(store.base_dir, "github", repository=fallback).store_identity` for `store = Store(root)` |
| `bindings` | Map from ticket IDs to independently verified `owner/name#number` links, empty for a new store |
| `limit` | Optional per-run change budget, default 8 |

## Operation

Run `python -m planfile.sync.workspace "$ROOT" --apply` for one reconciliation. For periodic
operation schedule this command with the same account. Stop that schedule to
pause writes. Retain the SQLite journal across restarts. A lost response to an
issue creation must be reconciled before another creation attempt.

New managed issues include a tracking marker, ticket ID, state and priority.
Use `--no-sync` on local-only tickets. Direct GitHub intake requires an open
issue by the enrolled owner with the `planfile-workspace` label. Intake does
not authorize execution. Shared bindings and conflicting changes can require
manual review.

Inspect `.planfile/sync/workspace-status.json` after applying. Monitor the
`heartbeat` Unix timestamp as well as `alerts`. Exit code 2 can indicate a
reconciliation alert or a command-line error. If startup fails, the previous
status file can remain in place.
