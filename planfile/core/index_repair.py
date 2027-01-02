"""Bounded reconciliation of canonical writes made during an index scan."""

from __future__ import annotations

import inspect
import json
import logging
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from yaml import YAMLError

from planfile.core.fastio import load_yaml_text, read_yaml_fast

if TYPE_CHECKING:
    from planfile.core.sqlite_index import SQLiteTicketIndex

# Never turn finalization into a second archive scan under the writer lock.
MAX_REPAIR_BYTES = 64 * 1024 * 1024
MAX_REPAIR_TICKETS = 2048
MAX_REPAIR_SECONDS = 20.0
MAX_STORED_CHANGED_SPRINTS = 8
_REPAIR_SQLITE_READ_TIMEOUT_SECONDS = 2.0
_LOCATOR_SNAPSHOT_KEY = "source_locator_snapshot_v1"
_LOGGER = logging.getLogger("planfile.index_repair")
_SHARD_TICKET_FILE_RE = re.compile(r"^tickets-.+\.yaml$")


class _RepairBudgetExceeded(Exception):
    def __init__(self, reason: str = "budget_exceeded") -> None:
        super().__init__(reason)
        self.reason = reason


def _fallback(reason: str, **fields) -> None:
    suffix = "".join(f" {k}={v}" for k, v in fields.items())
    _LOGGER.warning("ticket_index_reconcile_fallback reason=%s%s", reason, suffix)
    return None


def _accepts_timeout(fn) -> bool:
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        p.name == "timeout" or p.kind == inspect.Parameter.VAR_KEYWORD
        for p in params
    )


def _connect_repair_ro(index) -> sqlite3.Connection:
    connect = index._connect_routing
    if _accepts_timeout(connect):
        return connect(timeout=_REPAIR_SQLITE_READ_TIMEOUT_SECONDS)
    return connect()


def _open_repair_routing(index, signature: tuple):
    open_routing = index._routing_connection
    if _accepts_timeout(open_routing):
        return open_routing(signature, timeout=_REPAIR_SQLITE_READ_TIMEOUT_SECONDS)
    return open_routing(signature)


def _reraise_if_sqlite_contention(exc: BaseException) -> None:
    from planfile.core.sqlite_index import _is_sqlite_contention
    from planfile.core.store import TicketIndexContentionError

    for candidate in (exc, exc.__cause__, exc.__context__):
        if isinstance(candidate, sqlite3.DatabaseError) and _is_sqlite_contention(candidate):
            raise TicketIndexContentionError("ticket_index_repair_busy") from exc


def _budget_exceeded(started: float) -> bool:
    """Return True when the active repair budget is exhausted or disabled."""
    return MAX_REPAIR_SECONDS <= 0 or time.monotonic() - started > MAX_REPAIR_SECONDS


@dataclass(frozen=True)
class _LocatorSnapshot:
    path: Path
    signature: tuple | None
    locations: dict[str, str]
    byte_count: int

    def matches(self, store, signature: tuple) -> bool:
        return self.path == store._history_locations_path and self.signature == signature[2]


def _valid_locations(store, locations) -> bool:
    return isinstance(locations, dict) and all(
        isinstance(ticket, str) and ticket and isinstance(sprint, str)
        and store.SPRINT_ID_PATTERN.fullmatch(sprint)
        for ticket, sprint in locations.items()
    )


def capture_locator_snapshot(store, built_signature: tuple) -> _LocatorSnapshot | None:
    """Retain bounded locator metadata matching the generation before a scan.

    Read directly with a size cap: a cached/mirrored map or a stat-only size
    check must not qualify a different file version during an atomic replace.
    This preparation runs outside the writer lock; finalization rechecks it.
    """
    started = time.monotonic()
    expected = built_signature[2]
    if store._history_locations_signature() != expected:
        return None
    try:
        try:
            with store._history_locations_path.open("rb") as stream:
                raw = stream.read(MAX_REPAIR_BYTES + 1)
        except FileNotFoundError:
            raw = b""
        if len(raw) > MAX_REPAIR_BYTES:
            return None
        data = load_yaml_text(raw.decode("utf-8")) or {}
        locations = data.get("tickets", {}) if isinstance(data, dict) else None
        if not _valid_locations(store, locations):
            return None
        if (store._history_locations_signature() != expected
                or _budget_exceeded(started)):
            return None
        return _LocatorSnapshot(store._history_locations_path, expected, dict(locations), len(raw))
    except (OSError, UnicodeError, YAMLError):
        return None


def persist_locator_snapshot(
    index,
    signature: tuple,
    snapshot: _LocatorSnapshot,
    *,
    timeout: float = 1.0,
) -> bool:
    """Remember observed locator contents only while their index generation is current."""
    if snapshot.signature != signature[2]:
        return False
    if snapshot.signature is None:
        return True
    payload = json.dumps([str(snapshot.path), snapshot.signature, snapshot.locations],
                         separators=(",", ":"))
    if len(payload) > MAX_REPAIR_BYTES:
        return True
    try:
        uri = index.path.resolve().as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True, timeout=timeout)) as connection, connection:
            # The signature comparison and metadata write share one SQLite
            # statement, so a late worker cannot overwrite a newer generation.
            cursor = connection.execute(
                """
                INSERT INTO meta(key,value)
                SELECT ?,? WHERE EXISTS (
                    SELECT 1 FROM meta WHERE key='source_signature' AND value=?
                )
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
                """,
                (_LOCATOR_SNAPSHOT_KEY, payload, index.serialize_signature(signature)),
            )
            return cursor.rowcount > 0
    except sqlite3.DatabaseError:
        return False


def _valid_locator_stamp(value) -> tuple[int, int] | None:
    if (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and all(type(n) is int and n >= 0 for n in value)
    ):
        return (value[0], value[1])
    return None


def _restore_locator_snapshot(store, index, signature: tuple) -> _LocatorSnapshot | None:
    """Load optional, bounded metadata for the same path and source locator stamp."""
    if signature[2] is None:
        return None
    try:
        with closing(_connect_repair_ro(index)) as connection:
            row = connection.execute(
                """
                SELECT value FROM meta WHERE key=? AND typeof(value)='text'
                AND length(CAST(value AS BLOB)) BETWEEN 1 AND ?
                """,
                (_LOCATOR_SNAPSHOT_KEY, MAX_REPAIR_BYTES),
            ).fetchone()
        if row is None:
            return None
        payload = row[0]
        path, stamp, locations = json.loads(payload)
        if (path != str(store._history_locations_path)
                or _valid_locator_stamp(stamp) != signature[2]
                or not _valid_locations(store, locations)):
            return None
        return _LocatorSnapshot(store._history_locations_path, signature[2],
                                locations, len(payload.encode("utf-8")))
    except (ValueError, TypeError, RecursionError, sqlite3.DatabaseError) as exc:
        _reraise_if_sqlite_contention(exc)
        return None


def _changed_sprint_ids(before_rows: tuple, after_rows: tuple) -> set[str]:
    before = {(row[0], row[1]): row[2:] for row in before_rows}
    after = {(row[0], row[1]): row[2:] for row in after_rows}
    return {
        key[0]
        for key in before.keys() | after.keys()
        if before.get(key) != after.get(key)
    }


def _has_other_tickets(connection: sqlite3.Connection, changed: set[str]) -> bool:
    if not changed:
        return True
    placeholders = ", ".join("?" for _ in changed)
    return bool(
        connection.execute(
            f"SELECT EXISTS(SELECT 1 FROM tickets WHERE sprint NOT IN ({placeholders}))",
            tuple(sorted(changed)),
        ).fetchone()[0]
    )


def _indexed_ticket_sprints(index) -> dict[str, str] | None:
    """Read (id, sprint) from the committed projection without scanning full payloads."""
    try:
        with closing(_connect_repair_ro(index)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN")
            op_ready = connection.execute(
                "SELECT 1 FROM meta WHERE key='operational_version' AND value='1'"
            ).fetchone()
            table = "ticket_operational" if op_ready else "tickets"
            rows = connection.execute(f"SELECT id, sprint FROM {table}").fetchall()
            return {row["id"]: row["sprint"] for row in rows}
    except sqlite3.DatabaseError as exc:
        _reraise_if_sqlite_contention(exc)
        return None


def _indexed_sprints_for_ids(index, ids: set[str]) -> dict[str, str] | None:
    """Read committed (id, sprint) rows for bounded affected IDs without scanning unchanged archives."""
    if not ids:
        return {}
    sorted_ids = sorted(ids)
    result: dict[str, str] = {}
    try:
        with closing(_connect_repair_ro(index)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN")
            op_ready = connection.execute(
                "SELECT 1 FROM meta WHERE key='operational_version' AND value='1'"
            ).fetchone()
            table = "ticket_operational" if op_ready else "tickets"
            for start in range(0, len(sorted_ids), 500):
                chunk = sorted_ids[start:start + 500]
                placeholders = ", ".join("?" for _ in chunk)
                rows = connection.execute(
                    f"SELECT id, sprint FROM {table} WHERE id IN ({placeholders})",
                    chunk,
                ).fetchall()
                for row in rows:
                    result[row["id"]] = row["sprint"]
        return result
    except sqlite3.DatabaseError as exc:
        _reraise_if_sqlite_contention(exc)
        return None


def _removed_current_shards_are_archived(
    store, removed_sources, changed_sprints, indexed_sprints, locations, tickets,
) -> bool:
    """Prove every ticket indexed in a missing current shard reached daily history."""
    if not store._uses_sharded_storage():
        return False
    storage = store._sharded_storage()
    current_tickets = tickets("current")
    terminal_statuses = store._archive_config()["terminal_statuses"]
    verified_sources = set()
    for ticket_id, previous in indexed_sprints.items():
        if previous != "current":
            continue
        source = (previous, str(storage.shard_path(previous, ticket_id)))
        if source not in removed_sources:
            continue
        destination = locations.get(ticket_id)
        if (destination is None or destination not in changed_sprints
                or not re.fullmatch(r"history-[0-9]{4}-[0-9]{2}-[0-9]{2}", destination)
                or ticket_id in current_tickets):
            return False
        archived = tickets(destination).get(ticket_id)
        if (not isinstance(archived, dict) or archived.get("sprint") != destination
                or str(archived.get("status", "")).lower() not in terminal_statuses):
            return False
        verified_sources.add(source)
    return verified_sources == removed_sources


def _has_unmapped_earlier_copy(indexed_sprints, locations, affected, sprint_order, tickets) -> bool:
    """Check whether an unproven locator removal can change canonical precedence."""
    unmapped = {}
    for ticket_id, sprint in indexed_sprints.items():
        if sprint != "current" and ticket_id not in locations and ticket_id not in affected:
            unmapped.setdefault(sprint, set()).add(ticket_id)
    later_ids = set()
    for sprint in reversed(sprint_order):
        if later_ids and not later_ids.isdisjoint(tickets(sprint)):
            return True
        later_ids.update(unmapped.get(sprint, ()))
    return False


def _stored_baseline(index, target: tuple) -> tuple[tuple, int] | None:
    """Recover stamps for known sources from an existing, committed projection.

    Recover deferred writes from their contention token, or bounded sprint/archive
    rotations (including newly created daily history files and matching
    history-locations updates) when a full rebuild would also scan other tickets.
    """
    from planfile.core.sqlite_index import _SCHEMA_VERSION, RoutingSnapshotUnavailableError

    current_token = target[3]
    if current_token is not None and (not isinstance(current_token, str)
                                      or not re.fullmatch("[0-9a-f]{32}", current_token)):
        return None
    try:
        with closing(_connect_repair_ro(index)) as connection:
            row = connection.execute(
                "SELECT value, length(CAST(value AS BLOB)) FROM meta WHERE key='source_signature' "
                "AND typeof(value)='text' AND length(CAST(value AS BLOB)) BETWEEN 1 AND ? "
                "AND EXISTS (SELECT 1 FROM meta WHERE key='schema_version' AND value=?)",
                (MAX_REPAIR_BYTES, str(_SCHEMA_VERSION)),
            ).fetchone()
        if row is None:
            return None
        saved = json.loads(row[0])
        if not isinstance(saved, list) or len(saved) != len(target):
            return None
        sprints, journals, locator, token, revision = saved
        if revision != target[4]:
            return None
        if locator is None:
            saved_locator = None
        else:
            saved_locator = _valid_locator_stamp(locator)
            if saved_locator is None:
                return None
        locator_changed = saved_locator != target[2]
        if locator_changed and target[2] is None:
            return None
        if current_token is None and token is not None:
            return None
        if token is not None and (not isinstance(token, str) or not re.fullmatch("[0-9a-f]{32}", token)):
            return None
        if not isinstance(sprints, list) or not isinstance(journals, list):
            return None

        def valid_stamps(row, width):
            return (isinstance(row, list) and len(row) == width
                    and all(type(n) is int and n >= -1 for n in row[-2:]))

        target_sprint_keys = {(row[0], row[1]) for row in target[0]}
        seen_sprint_keys = set()
        for old in sprints:
            if not valid_stamps(old, 4) or not isinstance(old[0], str) or not isinstance(old[1], str):
                return None
            key = (old[0], old[1])
            if key in seen_sprint_keys:
                return None
            # An archive rotation can remove a current shard's last ticket.
            # Reconciliation must prove where its indexed tickets went.
            if key not in target_sprint_keys and not (locator_changed and key[0] == "current"):
                return None
            seen_sprint_keys.add(key)

        current_names = {row[0] for row in target[1]}
        if any(not valid_stamps(old, 3) or not isinstance(old[0], str)
               or old[0] not in current_names for old in journals):
            return None
        names = [row[0] for row in journals]
        if names != sorted(set(names)):
            return None
        baseline = (
            tuple(map(tuple, sprints)),
            tuple(map(tuple, journals)),
            saved_locator,
            token,
            revision,
        )
        if baseline[:2] == target[:2]:
            return None
        changed = _changed_sprint_ids(baseline[0], target[0])
        if locator_changed and (
            not changed or len(changed) > MAX_STORED_CHANGED_SPRINTS
        ):
            return None
        if locator_changed and saved_locator is not None and target[2][1] < saved_locator[1]:
            if not any(s not in ("current", "backlog") for s in changed):
                return None
        # Verify the routing generation and its required objects on a
        # read-only connection. Never initialize metadata to qualify a delta.
        with _open_repair_routing(index, baseline) as connection:
            # An interrupted receipt append can leave the journal ahead of SQLite
            # without changing a sprint, its locator or the contention token.
            if baseline[0] == target[0] and baseline[1] != target[1] and not locator_changed:
                return baseline, row[1]
            if token == current_token:
                if not changed or len(changed) > MAX_STORED_CHANGED_SPRINTS:
                    return None
                if not _has_other_tickets(connection, changed):
                    return None
            elif locator_changed and not _has_other_tickets(connection, changed):
                return None
            return baseline, row[1]
    except (ValueError, RecursionError, sqlite3.DatabaseError, RoutingSnapshotUnavailableError) as exc:
        _reraise_if_sqlite_contention(exc)
        return None


def _read_sprint_tickets(store, sprint):
    if store._uses_sharded_storage():
        snapshot = store._sharded_storage().load_sprint(sprint)
    else:
        snapshot = read_yaml_fast(store._sprint_file(sprint)) or {}
    return snapshot.get("sprint", snapshot).get("tickets") or {}


def _is_ticket_shard_path(path_str: str) -> bool:
    return bool(_SHARD_TICKET_FILE_RE.fullmatch(Path(path_str).name))


def _read_shard_tickets(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    data = read_yaml_fast(path) or {}
    if not isinstance(data, dict):
        return {}
    root = data.get("tickets")
    if root is None and isinstance(data.get("sprint"), dict):
        root = data["sprint"].get("tickets")
    return root if isinstance(root, dict) else {}


def _changed_ticket_shards_for_sprint(
    store,
    sprint: str,
    before_sources: dict[tuple[str, str], tuple],
    after_sources: dict[tuple[str, str], tuple],
    changed_source_keys: set[tuple[str, str]],
) -> set[str] | None:
    """Return changed tickets-*.yaml shard paths when a sharded sprint can skip untouched shards."""
    if not store._uses_sharded_storage():
        return None
    sprint_changed = [path for sp, path in changed_source_keys if sp == sprint]
    if not sprint_changed:
        return None
    changed_shards: set[str] = set()
    for path_str in sprint_changed:
        name = Path(path_str).name
        if name == "manifest.json":
            # ShardedYamlStorage always rewrites manifest.json on ticket upsert/delete.
            continue
        if name == "metadata.yaml":
            # Sprint envelope metadata does not carry ticket rows in SQLite.
            # Skip in-place rewrites so changed ticket shards stay scoped, while
            # sprint creation/deletion (absent from either side) falls back.
            key = (sprint, path_str)
            if key in before_sources and key in after_sources:
                continue
            return None
        if not _is_ticket_shard_path(path_str):
            return None
        changed_shards.add(path_str)
    if not changed_shards:
        return None
    all_sprint_shards = {
        path
        for (sp, path) in (before_sources.keys() | after_sources.keys())
        if sp == sprint and _is_ticket_shard_path(path)
    }
    if len(changed_shards) >= len(all_sprint_shards):
        return None
    return changed_shards


def _prepare_current_sprint(store, index, built_signature):
    if MAX_REPAIR_SECONDS <= 0:
        return None
    current = store.sprint_signature("current")
    if built_signature is None:
        target = store._ticket_index_signature()
        if index.is_current(target):
            return None
        stored = _stored_baseline(index, target)
        if stored is None:
            return None
        built_signature = stored[0]
    prev_current = tuple(row for row in built_signature[0] if row[0] == "current")
    if current == prev_current:
        return None
    if store._uses_sharded_storage():
        before_cur = {(row[0], row[1]): row[2:] for row in prev_current}
        after_cur = {(row[0], row[1]): row[2:] for row in current}
        changed_cur = {
            key
            for key in before_cur.keys() | after_cur.keys()
            if before_cur.get(key) != after_cur.get(key)
        }
        if _changed_ticket_shards_for_sprint(store, "current", before_cur, after_cur, changed_cur) is not None:
            return None
    if sum(max(row[-1], 0) for row in current) > MAX_REPAIR_BYTES:
        return None
    return current, _read_sprint_tickets(store, "current")


def _prepare_repair_records(
    store,
    ids: set[str],
    all_sprints: list[str],
    changed_sprints: set[str],
    locations: dict[str, str],
    prior_sprints: dict[str, str],
    removed_locators: set[str],
    *,
    ticket_in_sprint,
    check_budget,
    charge,
) -> tuple[list[dict], list[str]]:
    """Resolve canonical ticket locations and prepare the index delta under the caller's lock."""
    changed_ordered = [sprint for sprint in all_sprints if sprint in changed_sprints]
    records = []
    deleted = []
    for ticket_id in sorted(ids):
        check_budget()
        if ticket_id in removed_locators:
            candidates = dict.fromkeys(["current", *all_sprints])
        else:
            prior = prior_sprints.get(ticket_id)
            candidates = dict.fromkeys([
                "current",
                *([locations[ticket_id]] if ticket_id in locations else []),
                *changed_ordered,
                *(
                    [prior]
                    if prior is not None and prior not in changed_sprints
                    else []
                ),
                *(
                    ["backlog"]
                    if "backlog" in all_sprints and prior in changed_sprints
                    else []
                ),
            ])
        located = None
        for sprint in candidates:
            raw = ticket_in_sprint(sprint, ticket_id)
            if raw is not None:
                located = sprint, raw
                break
        if located is None:
            deleted.append(ticket_id)
            continue
        sprint, raw = located
        charge(store._ticket_evidence_path(ticket_id))
        if isinstance(raw, dict) and "id" not in raw:
            raw = dict(raw, id=ticket_id)
        model = store._ticket_from_data(raw)
        if model is None:
            deleted.append(ticket_id)
        else:
            records.append(store._ticket_index_record(model, sprint))
    return records, deleted


class _RepairReads:
    """One repair's byte and time budget, shared by full sprint and shard reads."""

    def __init__(
        self, store: Any, target: tuple, prepared_current: Any, started: float, consumed: int,
    ) -> None:
        self.store = store
        self.target = target
        self.prepared_current = prepared_current
        self.started = started
        self.consumed = consumed
        self.charged: set[Path] = set()
        self.snapshots: dict[str, dict[str, dict]] = {}
        self.shard_snapshots: dict[Path, dict[str, dict]] = {}

    def check_budget(self) -> None:
        if _budget_exceeded(self.started):
            raise _RepairBudgetExceeded("budget_time")

    def charge(self, path: Path) -> None:
        self.check_budget()
        if path not in self.charged:
            self.charged.add(path)
            try:
                self.consumed += path.stat().st_size
            except FileNotFoundError:
                pass
            if self.consumed > MAX_REPAIR_BYTES:
                raise _RepairBudgetExceeded("budget_bytes")

    def tickets(self, sprint: str) -> dict[str, dict]:
        if sprint not in self.snapshots:
            for path in self.store._sprint_storage_files(sprint):
                self.charge(path)
            if sprint == "current" and self.prepared_current is not None:
                from planfile.core.store import TicketIndexContentionError

                current_signature, current_tickets = self.prepared_current
                if tuple(row for row in self.target[0] if row[0] == "current") != current_signature:
                    raise TicketIndexContentionError("ticket_index_current_changed_during_repair")
                self.snapshots[sprint] = current_tickets
            else:
                self.snapshots[sprint] = _read_sprint_tickets(self.store, sprint)
            self.check_budget()
        return self.snapshots[sprint]

    def shard_tickets(self, path: Path) -> dict[str, dict]:
        if path not in self.shard_snapshots:
            self.charge(path)
            self.shard_snapshots[path] = _read_shard_tickets(path)
            self.check_budget()
        return self.shard_snapshots[path]

    def ticket_in_sprint(self, sprint: str, ticket_id: str) -> dict | None:
        if (
            sprint in self.snapshots
            or (sprint == "current" and self.prepared_current is not None)
            or not self.store._uses_sharded_storage()
        ):
            return self.tickets(sprint).get(ticket_id)
        return self.shard_tickets(self.store._sharded_storage().shard_path(sprint, ticket_id)).get(ticket_id)


def _changed_keys(before: dict, after: dict) -> set:
    return {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}


def _repair_sources(
    store: Any, built_signature: tuple, target: tuple,
) -> tuple[set[str], dict[str, set[str]], set, set[str]]:
    before_sources = {(row[0], row[1]): row[2:] for row in built_signature[0]}
    after_sources = {(row[0], row[1]): row[2:] for row in target[0]}
    changed_source_keys = _changed_keys(before_sources, after_sources)
    changed_sprints = {key[0] for key in changed_source_keys}
    changed_shards_by_sprint: dict[str, set[str]] = {}
    for sp in changed_sprints:
        scoped_shards = _changed_ticket_shards_for_sprint(
            store, sp, before_sources, after_sources, changed_source_keys,
        )
        if scoped_shards is not None:
            changed_shards_by_sprint[sp] = scoped_shards
    before_evidence = {row[0]: row[1:] for row in built_signature[1]}
    after_evidence = {row[0]: row[1:] for row in target[1]}
    ids = {name.removesuffix(".jsonl")
           for name in _changed_keys(before_evidence, after_evidence)}
    return changed_sprints, changed_shards_by_sprint, before_sources.keys() - after_sources.keys(), ids


def _collect_changed_sprint_ids(
    store: Any, index: Any, ids: set[str], changed_sprints: set[str],
    changed_shards_by_sprint: dict[str, set[str]], reads: _RepairReads,
) -> None:
    """Include deleted tickets from the index, limiting sharded reads to changed files."""
    with closing(_connect_repair_ro(index)) as connection:
        connection.row_factory = sqlite3.Row
        for sprint in sorted(changed_sprints):
            if sprint in changed_shards_by_sprint:
                storage = store._sharded_storage()
                scoped_set = changed_shards_by_sprint[sprint]
                for path_str in sorted(scoped_set):
                    ids.update(reads.shard_tickets(Path(path_str)))
                    if len(ids) > MAX_REPAIR_TICKETS:
                        raise _RepairBudgetExceeded("budget_tickets")
                cursor = connection.execute(
                    "SELECT id FROM tickets WHERE sprint=?",
                    (sprint,),
                )
                for idx_row, row in enumerate(cursor, start=1):
                    if idx_row % 1000 == 0:
                        reads.check_budget()
                    tid = row["id"]
                    if str(storage.shard_path(sprint, tid)) in scoped_set:
                        ids.add(tid)
                        if len(ids) > MAX_REPAIR_TICKETS:
                            raise _RepairBudgetExceeded("budget_tickets")
            else:
                ids.update(reads.tickets(sprint))
                # Read identities only, never deserialize historical payloads.
                rows = connection.execute(
                    "SELECT id FROM tickets WHERE sprint=? LIMIT ?",
                    (sprint, MAX_REPAIR_TICKETS + 1),
                ).fetchall()
                ids.update(row["id"] for row in rows)
                if len(ids) > MAX_REPAIR_TICKETS:
                    raise _RepairBudgetExceeded("budget_tickets")


def _repair_locations(
    store: Any, index: Any, target: tuple, locator_snapshot: _LocatorSnapshot | None,
    from_stored_baseline: bool, locator_changed: bool, removed_sources: set,
    changed_sprints: set[str], ids: set[str], reads: _RepairReads,
) -> tuple[dict, dict | None, _LocatorSnapshot | None] | None:
    """Update the affected IDs and resolve their locator view before reading sprints."""
    indexed_sprints = None
    latest = None
    if locator_changed:
        latest = capture_locator_snapshot(store, target)
        if latest is None:
            _fallback("latest_locator_capture_failed")
            return None
        locations = latest.locations
        use_locator_delta = False
        if locator_snapshot is not None:
            locator_delta = _changed_keys(locator_snapshot.locations, locations)
            # A new mapping into a changed source cannot affect a ticket
            # outside this delta. Keep the projection checks for remaps,
            # removals and any missing source shard on cold recovery.
            use_locator_delta = not from_stored_baseline or (
                not removed_sources
                and all(
                    ticket_id not in locator_snapshot.locations
                    and locations[ticket_id] in changed_sprints
                    for ticket_id in locator_delta
                )
            )
            if use_locator_delta:
                ids.update(locator_delta)
        if not use_locator_delta:
            indexed_sprints = _indexed_ticket_sprints(index)
            reads.check_budget()
            if indexed_sprints is None:
                _fallback("indexed_sprints_none")
                return None
            mismatched = [
                (tid, loc_sprint)
                for tid, loc_sprint in locations.items()
                if indexed_sprints.get(tid) != loc_sprint
            ]
            if any(
                loc_sprint not in changed_sprints
                and indexed_sprints.get(tid) not in changed_sprints
                for tid, loc_sprint in mismatched
            ):
                _fallback("locator_outside_changed_sprints", mismatched=len(mismatched))
                return None
            if removed_sources and not _removed_current_shards_are_archived(
                store, removed_sources, changed_sprints, indexed_sprints, locations, reads.tickets,
            ):
                _fallback("removed_shards_unverified", removed=len(removed_sources))
                return None
            ids.update(tid for tid, _ in mismatched)
    else:
        locations = store._history_locations()
    return locations, indexed_sprints, latest


def reconcile_index(
    store: Any, index: SQLiteTicketIndex, built_signature: tuple | None = None, *,
    locator_snapshot: _LocatorSnapshot | None = None,
) -> dict | None:
    """Make a scanned projection current using only a small changed-source set.

    A rebuild may have observed either version of any changed source. Refresh
    every ID in those sprints (including IDs no longer present) and every
    changed evidence journal, resolving canonical location precedence again.
    Writers use the same mutation lock, so the final signature and payloads
    describe one state. Locator changes require a matching captured baseline
    (or, for stored-baseline recovery, verification that every locator delta
    belongs to the bounded changed-sprint set); an unknown baseline or a large
    delta stays stale. Parse a changed current sprint before taking the writer
    lock, then verify its source signature before using the prepared records.
    """
    if (
        built_signature is not None
        and locator_snapshot is not None
        and locator_snapshot.matches(store, built_signature)
    ):
        # Preserve the rebuilt generation's verified locator outside the writer
        # lock so a contention/budget abort never leaves source_signature ahead
        # of source_locator_snapshot_v1.
        persist_locator_snapshot(index, built_signature, locator_snapshot)
    prepared_current = _prepare_current_sprint(store, index, built_signature)
    with store.mutation_lock():
        # Start the repair time budget only after acquiring the writer lock so
        # lock-acquisition waits and unlocked pre-parsing do not force a full
        # archive rebuild.
        started = time.monotonic()
        target = store._ticket_index_signature()
        stored_bytes = 0
        from_stored_baseline = built_signature is None
        if built_signature is None:
            if index.is_current(target):
                return index.status(target) | {"rebuilt": False}
            prior = _stored_baseline(index, target)
            if prior is None:
                _fallback("stored_baseline_none")
                return None
            built_signature, stored_bytes = prior
        if target == built_signature:
            return index.status(target) | {"rebuilt": True}
        locator_changed = target[2] != built_signature[2]
        if locator_snapshot is not None and (
            not locator_changed or not locator_snapshot.matches(store, built_signature)
        ):
            locator_snapshot = None
        if locator_changed and from_stored_baseline and locator_snapshot is None:
            locator_snapshot = _restore_locator_snapshot(store, index, built_signature)
        if locator_changed and not from_stored_baseline and locator_snapshot is None:
            _fallback("locator_snapshot_missing")
            return None

        consumed = stored_bytes + (locator_snapshot.byte_count if locator_snapshot is not None else 0)
        reads = _RepairReads(store, target, prepared_current, started, consumed)
        changed_sprints, changed_shards_by_sprint, removed_sources, ids = _repair_sources(
            store, built_signature, target,
        )
        try:
            if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", ticket_id) for ticket_id in ids):
                _fallback("invalid_evidence_ticket_id")
                return None
            reads.charge(store._history_locations_path)
            view = _repair_locations(
                store, index, target, locator_snapshot, from_stored_baseline, locator_changed,
                removed_sources, changed_sprints, ids, reads,
            )
            if view is None:
                return None
            locations, indexed_sprints, latest = view
            if changed_sprints:
                try:
                    _collect_changed_sprint_ids(
                        store, index, ids, changed_sprints, changed_shards_by_sprint, reads,
                    )
                except sqlite3.DatabaseError as exc:
                    _reraise_if_sqlite_contention(exc)
                    _fallback("changed_sprints_sqlite_error", error=type(exc).__name__)
                    return None
            if len(ids) > MAX_REPAIR_TICKETS:
                raise _RepairBudgetExceeded("budget_tickets")
            all_sprints = store._all_sprint_ids()
            if indexed_sprints is not None and built_signature[2] is not None:
                if locator_snapshot is None:
                    if _has_unmapped_earlier_copy(indexed_sprints, locations, ids, all_sprints, reads.tickets):
                        _fallback("unmapped_earlier_copy")
                        return None
                elif locator_snapshot.locations.keys() - locations.keys() - ids:
                    _fallback("removed_locator_outside_ids")
                    return None
            prior_sprints = (
                {tid: indexed_sprints[tid] for tid in ids if tid in indexed_sprints}
                if indexed_sprints is not None
                else _indexed_sprints_for_ids(index, ids)
            )
            if prior_sprints is None:
                _fallback("prior_sprints_none")
                return None
            removed_locators = (
                locator_snapshot.locations.keys() - locations.keys()
                if locator_snapshot is not None
                else set()
            )
            records, deleted = _prepare_repair_records(
                store, ids, all_sprints, changed_sprints, locations, prior_sprints,
                removed_locators, ticket_in_sprint=reads.ticket_in_sprint,
                check_budget=reads.check_budget, charge=reads.charge,
            )
            reads.check_budget()
            # External file editors may not honor the canonical mutation lock.
            if store._ticket_index_signature() != target:
                _fallback("signature_changed_pre_apply")
                return None
            index.apply(upserts=records, deletes=deleted, signature=target)
            if store._ticket_index_signature() != target:
                _fallback("signature_changed_post_apply")
                return None
            if latest is not None:
                persist_locator_snapshot(index, target, latest)
            return index.status(target) | {"rebuilt": True, "reconciled": len(ids)}
        except _RepairBudgetExceeded as exc:
            _fallback(exc.reason, consumed_bytes=reads.consumed, ids=len(ids))
            return None
