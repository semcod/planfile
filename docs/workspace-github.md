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

## Recover one uncertain creation

If a creation timed out and the local ticket later changed, the timer can
report `pending_revision_changed`. Keep the original journal and the local
status. The operator can inspect just that ticket under the workspace lock.

```sh
python -m planfile.sync.workspace "$ROOT" --reconcile-create "$TICKET"
```

Set `TICKET` to the exact Planfile ID. Check the returned ticket, repository,
numeric repository ID, action and issue number. The preview checks the
enrolled account and repository, scans open and closed issues, and verifies
any matching issue against the original metadata. It neither dispatches a
creation nor changes the journal. Save the returned `revision` as `REVISION`.
A changed ticket, pending job, repository identity or match requires a fresh
preview. Never edit SQLite to force another attempt.

For `bind` or `restore_baseline`, authorize the verified match with

```sh
python -m planfile.sync.workspace "$ROOT" --reconcile-create "$TICKET" \
  --apply --expect-revision "$REVISION"
```

For `replace_missing`, first establish that the earlier request has settled
and that no issue was transferred, deleted or edited beyond recognition.
A search can only see issues still visible to this account. If the evidence
is uncertain, keep the job pending. Only the operator may authorize one
replacement using the original tracking metadata.

```sh
python -m planfile.sync.workspace "$ROOT" --reconcile-create "$TICKET" \
  --apply --expect-revision "$REVISION" --replace-missing
```

The journal records the previous job in `create_recovery` before dispatch
and at binding and resolution. A lost replacement response permits readback
only. On `readback_only`, investigate the previous dispatch and repeat the
preview when evidence changes. Ambiguous markers, unexpected edits, busy
tickets and shared bindings also require investigation.

Check the returned `applied` flag and issue number. Recovery preserves the
current local ticket and the original issue projection. The next normal sync
can then close the issue for a completed ticket or propagate a priority change.
Verify that run's heartbeat and issue state. Single-ticket recovery does not
replace the scheduled worker's status file or process other jobs.
