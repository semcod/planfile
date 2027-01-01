# Recover a duplicated workspace tracking issue

Use this procedure when a repository imports a [workspace issue](workspace-github.md)
as a local ticket such as `GITHUB-42` and writes it back to the same issue.
The workspace ticket still owns the original link. Keep both local records
and the issue intact while you establish what changed.

## Recognize the original

A generated issue titled `[PLF-123] Workspace task · high` can have this body.

```text
<!-- planfile:deduplication-key=example/library:0123456789abcdef:PLF-123 -->
Planfile `PLF-123` · `open` · `high`

Tracking only. Details remain in the originating workspace.
```

The marker identifies the repository, originating store and ticket. Different
stores can both allocate `PLF-123`. An ordinary issue can also quote a marker.
A marker by itself gives no permission to edit an issue.

A repository sync can append a second copy between
`<!-- planfile:description:start -->` and `<!-- planfile:description:end -->`,
sometimes followed inside that section by a generated effort estimate.
The repository copy can acquire a default priority of `normal` and add a
`priority-normal` label even though the workspace priority is still `high`.

## Inspect one binding

1. Read the central ticket and its sync journal. Check the enrolled account,
   numeric repository ID, visibility, issue number, URL and immutable issue
   node ID. Confirm exactly one central ticket owns the link. Retain the
   original managed revision, the local state and priority, and any pending
   operation. A busy ticket can have a delayed projection.
2. Set `REPO` to the verified owner and repository, such as `example/library`,
   and `NUMBER` to the issue number. This read-only request returns metadata
   and a count of all markers. It omits the body.

```sh
gh api "repos/$REPO/issues/$NUMBER" --jq '
  {number, node_id, html_url, state, state_reason, updated_at,
   is_pr: has("pull_request"), labels: [.labels[].name],
   marker_count: [(.body // "") | scan("<!-- planfile:deduplication-key=")] | length}'
```

3. Compare the issue and edit history privately with the last verified
   workspace projection. Check the original author, title, exact body bytes,
   every label event and the repository mirror. The duplicate must reproduce
   that same projection and the exact generated suffix. Stop for review on a
   human edit, missing history, unknown text, another store, a pull request,
   ambiguous ownership or any change to the ticket or issue during inspection.

## Restore only verified generated content

- First confirm that repository sync excludes this record on both import and
  writeback. Check the version actually running. A source change alone cannot
  prevent another write from an older worker.
- With explicit repair authority, use the workspace owner's scoped adapter
  under its normal lock. Recheck the local snapshot, journal revision, issue
  node and remote revision immediately before writing. Restore only the
  generated body and labels proven to have been introduced by that sync.
  Keep the original link, state, priority, comments and other labels.
- Re-read the same issue and verify the restored content before the adapter
  records a managed baseline. If the result is uncertain, read back before
  retrying. Leave the conflict open if the adapter cannot verify the repair.
  Never edit SQLite directly. `--reconcile-create` handles an uncertain
  creation. It cannot repair an already bound issue with an edited body.
- After the next normal synchronization, take a second observation. Require
  one marker, the same node, matching state and priority, an unchanged
  managed revision and no new mirror. Keep any existing mirror as evidence.
  Do not recreate the issue, delete local tickets or run a fleet-wide repair.
