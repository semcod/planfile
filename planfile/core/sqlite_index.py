"""Disposable SQLite materialized index for Planfile ticket snapshots."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from itertools import islice
from pathlib import Path
from typing import Any

from planfile.utils.repository import normalize_repository

SQLITE_INDEX_SCHEMA = "planfile.sqlite-ticket-index/v1"
_SCHEMA_VERSION = 1
_REBUILD_BATCH_SIZE = 128
_SOURCE_INDEXED_AT_NS_KEY = "source_indexed_at_ns"
_WAL_JOURNAL_SIZE_LIMIT_BYTES = 64 * 1024 * 1024
_OPERATIONAL_STRIPPED_FIELDS = (
    "history",
    "dsl",
    "file",
    "files",
    "integration",
    "llm_hints",
    "sync",
)


def _is_sqlite_contention(error: sqlite3.DatabaseError) -> bool:
    code = getattr(error, "sqlite_errorcode", None)
    if code is not None:
        return isinstance(code, int) and code & 0xFF in (5, 6)
    # Python 3.10 lacks sqlite_errorcode; do not classify arbitrary messages.
    message = str(error).lower()
    return message in {
        "database is locked", "database table is locked", "database schema is locked"
    } or message.startswith(("database table is locked: ", "database schema is locked: "))


class RoutingSnapshotUnavailableError(RuntimeError):
    """Bounded discovery requires an already current routing projection."""


class UnverifiedTicketPayloadError(sqlite3.OperationalError):
    """The snapshot changed between the store's currency check and the read."""


class SQLiteTicketIndex:
    """Indexed projection of YAML/JSONL sources.

    The database is never the only copy of a ticket. A corrupt, missing or stale
    index can be deleted and rebuilt from the durable Planfile files.
    """

    def __init__(self, path: Path, *, require_full_payloads: bool = False) -> None:
        self.path = Path(path)
        # Standalone projection clients can still repair routes from legacy rows.
        # The store must never treat those rows as complete ticket documents.
        self.require_full_payloads = require_full_payloads

    @staticmethod
    def _track_payloads(connection: sqlite3.Connection) -> None:
        """Invalidate the full-row contract even when a writer reuses the signature.

        Older writers also maintain projection_pending and can clear it after
        deriving secondary tables from truncated JSON. Keep this proof separate.
        The table format stays at v1. Tracking must be present in addition to
        the schema stamp. Removing it also stops incremental repair from treating
        such a generation as a complete baseline.
        """
        for event in ("insert", "update", "delete"):
            connection.execute(
                f"CREATE TRIGGER IF NOT EXISTS tickets_payload_{event} "
                f"AFTER {event.upper()} ON tickets BEGIN "
                "DELETE FROM meta WHERE key='schema_version'; END"
            )

    @staticmethod
    def _stamp_payloads(connection: sqlite3.Connection) -> None:
        connection.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)",
            (str(_SCHEMA_VERSION),),
        )

    @staticmethod
    def _payloads_complete(connection: sqlite3.Connection) -> bool:
        # At most three schema rows. Discovery never counts or materializes tickets.
        triggers = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='tickets' "
            "AND name IN ('tickets_payload_insert','tickets_payload_update',"
            "'tickets_payload_delete') AND EXISTS "
            "(SELECT 1 FROM meta WHERE key='schema_version' AND value=?)",
            (str(_SCHEMA_VERSION),),
        ).fetchall()
        return len(triggers) == 3

    def _usable(self, connection: sqlite3.Connection) -> bool:
        return not self.require_full_payloads or self._payloads_complete(connection)

    @staticmethod
    def serialize_signature(signature: tuple) -> str:
        return json.dumps(signature, ensure_ascii=False, separators=(",", ":"))

    def _connect(self, *, timeout: float = 10) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=timeout)
        try:
            connection.row_factory = sqlite3.Row
            journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
            if str(journal_mode).lower() != "wal":
                connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
            connection.execute("PRAGMA foreign_keys=ON")
            initialized = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
            ).fetchone()
            if initialized is None:
                self._initialize(connection)
            self._ensure_status_index(connection)
            self._ensure_routes(connection)
            self._ensure_operational(connection)
            self._ensure_labels(connection)
            self._repair_projections(connection)
        except BaseException:
            connection.close()
            raise
        return connection

    @staticmethod
    def _ensure_status_index(connection: sqlite3.Connection) -> None:
        # Cross-sprint controllers filter by status, then paginate by position.
        # A sprint-leading index cannot serve that query; scanning position can
        # read the entire archive even when the requested status has no rows.
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name='tickets_status_position'"
        ).fetchone():
            return
        connection.execute(
            "CREATE INDEX IF NOT EXISTS tickets_status_position ON tickets(status, position)"
        )

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        # SQLite's own context manager commits/rolls back but does not close.
        with closing(self._connect()) as connection:
            with connection:
                yield connection

    def _connect_routing(self, *, timeout: float = 0.25) -> sqlite3.Connection:
        uri = self.path.resolve().as_uri() + "?mode=ro"
        return sqlite3.connect(uri, uri=True, timeout=timeout)

    @contextmanager
    def _routing_connection(
        self, signature: tuple, *, timeout: float | None = None,
    ) -> Iterator[sqlite3.Connection]:
        """Open a current read-only snapshot without initialization or upgrades."""
        try:
            connector = (
                self._connect_routing()
                if timeout is None
                else self._connect_routing(timeout=timeout)
            )
            with closing(connector) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute("BEGIN")
                metadata = dict(connection.execute(
                    "SELECT key,value FROM meta WHERE key IN ('source_signature','routes_version')"
                ).fetchall())
                if (metadata.get("source_signature") != self.serialize_signature(signature)
                        or metadata.get("routes_version") != "1"
                        or not self._usable(connection)):
                    raise RoutingSnapshotUnavailableError("ticket_index_stale")
                required = {"routes_identity", "routes_queue", "routes_repository_queue"}
                present = {row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' "
                    "AND name IN ('routes_identity','routes_queue','routes_repository_queue')"
                )}
                if present != required or not self._projections_current(connection):
                    raise RoutingSnapshotUnavailableError("ticket_index_routes_unavailable")
                yield connection
        except (sqlite3.DatabaseError, json.JSONDecodeError) as error:
            raise RoutingSnapshotUnavailableError("ticket_index_unavailable") from error

    @contextmanager
    def _dag_connection(self, signature: tuple) -> Iterator[sqlite3.Connection]:
        """Open a consistent read-only snapshot matching signature without loading ticket_json."""
        if not self.path.exists():
            raise RoutingSnapshotUnavailableError("ticket_index_unavailable")
        try:
            with closing(self._connect_routing()) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute("BEGIN")
                metadata = dict(
                    connection.execute(
                        "SELECT key, value FROM meta WHERE key IN ('source_signature', 'schema_version')"
                    ).fetchall()
                )
                if (
                    metadata.get("source_signature") != self.serialize_signature(signature)
                    or metadata.get("schema_version") != str(_SCHEMA_VERSION)
                    or not self._usable(connection)
                ):
                    raise RoutingSnapshotUnavailableError("ticket_index_stale")
                yield connection
        except RoutingSnapshotUnavailableError:
            raise
        except (sqlite3.DatabaseError, json.JSONDecodeError, OSError) as error:
            raise RoutingSnapshotUnavailableError("ticket_index_unavailable") from error

    @staticmethod
    def _initialize(connection: sqlite3.Connection) -> None:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tickets (
                id TEXT PRIMARY KEY,
                sprint TEXT NOT NULL,
                status TEXT NOT NULL,
                priority TEXT NOT NULL,
                source TEXT,
                queue TEXT NOT NULL,
                created_at TEXT,
                updated_at TEXT,
                position INTEGER NOT NULL,
                ticket_json TEXT NOT NULL,
                summary_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS tickets_sprint_position
                ON tickets(sprint, position);
            CREATE INDEX IF NOT EXISTS tickets_sprint_status_priority
                ON tickets(sprint, status, priority, position);
            CREATE INDEX IF NOT EXISTS tickets_position ON tickets(position);
            CREATE INDEX IF NOT EXISTS tickets_source
                ON tickets(source, position);
            CREATE TABLE IF NOT EXISTS dependencies (
                ticket_id TEXT NOT NULL,
                blocked_by TEXT NOT NULL,
                PRIMARY KEY(ticket_id, blocked_by),
                FOREIGN KEY(ticket_id) REFERENCES tickets(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS dependencies_blocked_by
                ON dependencies(blocked_by);
            """
        )
        connection.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES('schema', ?)",
            (SQLITE_INDEX_SCHEMA,),
        )
        connection.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)",
            (str(_SCHEMA_VERSION),),
        )
        connection.commit()

    @staticmethod
    def _route(row: dict[str, Any]) -> dict[str, Any]:
        payload = json.loads(row["ticket_json"])
        execution = payload.get("execution") or {}
        inputs = payload.get("inputs") or {}
        task = inputs.get("api_body") or {}
        source = task.get("source") if isinstance(task, dict) else None
        reference = (payload.get("sync") or {}).get("github") or {}
        identities = set()
        for candidate in (source, reference):
            if not isinstance(candidate, dict):
                continue
            repository = candidate.get("repository") or candidate.get("repo")
            issue = candidate.get("issue")
            try:
                repository = normalize_repository(repository)
                if repository and not isinstance(issue, bool) and str(issue).isdigit() and int(issue) > 0:
                    identities.add((repository, int(issue)))
            except ValueError:
                continue
        # Conflicting references cannot choose a repository on the caller's behalf.
        repository, issue = next(iter(identities)) if len(identities) == 1 else (None, None)
        return {
            "id": row["id"], "repository": repository, "issue": issue,
            "queue": row["queue"], "state": execution.get("state") or "pending",
            "active": int(row["status"] not in ("done", "canceled")),
            "position": row["position"],
        }

    @classmethod
    def _write_routes(cls, connection: sqlite3.Connection, rows) -> None:
        connection.executemany(
            """INSERT OR REPLACE INTO ticket_routes
               (id, repository, issue, queue, state, active, position)
               VALUES (:id, :repository, :issue, :queue, :state, :active, :position)""",
            (cls._route(row) for row in rows),
        )

    @classmethod
    def _ensure_routes(cls, connection: sqlite3.Connection) -> None:
        if connection.execute("SELECT 1 FROM meta WHERE key='routes_version' AND value='1'").fetchone():
            return
        # Upgrade the disposable projection once, atomically, including concurrent opens.
        connection.execute("BEGIN IMMEDIATE")
        try:
            if connection.execute("SELECT 1 FROM meta WHERE key='routes_version' AND value='1'").fetchone():
                connection.commit()
                return
            connection.execute("""CREATE TABLE IF NOT EXISTS ticket_routes (
                id TEXT PRIMARY KEY REFERENCES tickets(id) ON DELETE CASCADE,
                repository TEXT, issue INTEGER, queue TEXT NOT NULL,
                state TEXT NOT NULL, active INTEGER NOT NULL, position INTEGER NOT NULL
            )""")
            connection.execute("CREATE INDEX IF NOT EXISTS tickets_position ON tickets(position)")
            for name, columns in (
                ("identity", "repository, issue, position, id"),
                ("queue", "queue, state, active, position, id"),
                ("repository_queue", "queue, state, active, repository, position, id"),
            ):
                connection.execute(f"CREATE INDEX IF NOT EXISTS routes_{name} ON ticket_routes({columns})")
            cursor = connection.execute("SELECT id, queue, status, position, ticket_json FROM tickets")
            while batch := cursor.fetchmany(_REBUILD_BATCH_SIZE):
                cls._write_routes(connection, batch)
            connection.execute("INSERT OR REPLACE INTO meta VALUES ('routes_version', '1')")
            connection.commit()
        except BaseException:
            connection.rollback()
            connection.close()
            raise

    @staticmethod
    def project_operational_record(record: dict[str, Any]) -> dict[str, Any]:
        """Strip unbounded history, sync, and context fields for operational queue views."""
        payload = dict(record)
        for field in _OPERATIONAL_STRIPPED_FIELDS:
            payload.pop(field, None)
        source = payload.get("source")
        if isinstance(source, dict):
            source_copy = dict(source)
            source_copy.pop("context", None)
            if source_copy:
                payload["source"] = source_copy
            else:
                payload.pop("source", None)
        outputs = payload.get("outputs")
        if isinstance(outputs, dict):
            outputs_copy = dict(outputs)
            outputs_copy.pop("notes", None)
            outputs_copy.pop("artifacts", None)
            if outputs_copy:
                payload["outputs"] = outputs_copy
            else:
                payload.pop("outputs", None)
        return payload

    @classmethod
    def _operational_row(cls, row: dict[str, Any] | sqlite3.Row) -> dict[str, Any]:
        payload = cls.project_operational_record(json.loads(row["ticket_json"]))
        return {
            "id": row["id"],
            "sprint": row["sprint"],
            "status": row["status"],
            "priority": row["priority"],
            "source": row["source"],
            "position": row["position"],
            "operational_json": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        }

    @classmethod
    def _write_operational(cls, connection: sqlite3.Connection, rows) -> None:
        connection.executemany(
            """INSERT OR REPLACE INTO ticket_operational
               (id, sprint, status, priority, source, position, operational_json)
               VALUES (:id, :sprint, :status, :priority, :source, :position, :operational_json)""",
            (cls._operational_row(row) for row in rows),
        )

    @classmethod
    def _ensure_operational(cls, connection: sqlite3.Connection) -> None:
        if connection.execute("SELECT 1 FROM meta WHERE key='operational_version' AND value='1'").fetchone():
            return
        connection.execute("BEGIN IMMEDIATE")
        try:
            if connection.execute("SELECT 1 FROM meta WHERE key='operational_version' AND value='1'").fetchone():
                connection.commit()
                return
            connection.execute("""CREATE TABLE IF NOT EXISTS ticket_operational (
                id TEXT PRIMARY KEY REFERENCES tickets(id) ON DELETE CASCADE,
                sprint TEXT NOT NULL,
                status TEXT NOT NULL,
                priority TEXT NOT NULL,
                source TEXT,
                position INTEGER NOT NULL,
                operational_json TEXT NOT NULL
            )""")
            for name, columns in (
                ("sprint_position", "sprint, position"),
                ("sprint_status_priority", "sprint, status, priority, position"),
                ("status_position", "status, position"),
                ("position", "position"),
                ("source", "source, position"),
            ):
                connection.execute(f"CREATE INDEX IF NOT EXISTS operational_{name} ON ticket_operational({columns})")
            cursor = connection.execute(
                "SELECT id, sprint, status, priority, source, position, ticket_json FROM tickets"
            )
            while batch := cursor.fetchmany(_REBUILD_BATCH_SIZE):
                cls._write_operational(connection, batch)
            connection.execute("INSERT OR REPLACE INTO meta VALUES ('operational_version', '1')")
            connection.commit()
        except BaseException:
            connection.rollback()
            connection.close()
            raise

    @staticmethod
    def _extract_labels(ticket_json: str) -> list[str]:
        payload = json.loads(ticket_json)
        raw_labels = payload.get("labels")
        if not isinstance(raw_labels, list):
            return []
        seen: set[str] = set()
        labels: list[str] = []
        for item in raw_labels:
            if isinstance(item, str):
                label = item.strip()
                if label and label not in seen:
                    seen.add(label)
                    labels.append(label)
        return labels

    @classmethod
    def _write_labels(cls, connection: sqlite3.Connection, rows) -> None:
        pairs: list[tuple[str, str]] = []
        for row in rows:
            ticket_id = row["id"]
            for label in cls._extract_labels(row["ticket_json"]):
                pairs.append((label, ticket_id))
        if pairs:
            connection.executemany(
                "INSERT OR IGNORE INTO ticket_labels(label, ticket_id) VALUES (?, ?)",
                pairs,
            )

    @classmethod
    def _ensure_labels(cls, connection: sqlite3.Connection) -> None:
        if connection.execute("SELECT 1 FROM meta WHERE key='labels_version' AND value='1'").fetchone():
            return
        connection.execute("BEGIN IMMEDIATE")
        try:
            if connection.execute("SELECT 1 FROM meta WHERE key='labels_version' AND value='1'").fetchone():
                connection.commit()
                return
            connection.execute(
                """CREATE TABLE IF NOT EXISTS ticket_labels (
                    label TEXT NOT NULL,
                    ticket_id TEXT NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
                    PRIMARY KEY(label, ticket_id)
                )"""
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS ticket_labels_ticket_id ON ticket_labels(ticket_id)"
            )
            cursor = connection.execute("SELECT id, ticket_json FROM tickets")
            while batch := cursor.fetchmany(_REBUILD_BATCH_SIZE):
                cls._write_labels(connection, batch)
            connection.execute("INSERT OR REPLACE INTO meta VALUES ('labels_version', '1')")
            connection.commit()
        except BaseException:
            connection.rollback()
            connection.close()
            raise

    @staticmethod
    def _projections_current(connection: sqlite3.Connection) -> bool:
        """Return whether every writer since the last repair kept the derived tables.

        An older Planfile version updates ``tickets`` and the source signature
        without knowing the newer derived tables. The triggers are stored in the
        database, so they record the changed rows for every version.
        """
        triggers = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' "
            "AND name IN ('tickets_pending_insert','tickets_pending_update')"
        ).fetchall()
        return len(triggers) == 2 and connection.execute(
            "SELECT 1 FROM projection_pending LIMIT 1"
        ).fetchone() is None

    @classmethod
    def _repair_projections(cls, connection: sqlite3.Connection) -> None:
        """Refresh the derived rows that the last writers did not maintain."""
        if cls._projections_current(connection):
            return
        connection.execute("BEGIN IMMEDIATE")
        try:
            # The second trigger is created last, so it proves complete tracking.
            tracked = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='tickets_pending_update'"
            ).fetchone()
            if not tracked:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS projection_pending (id TEXT PRIMARY KEY) WITHOUT ROWID"
                )
                for event in ("insert", "update"):
                    # No OR IGNORE: the conflict clause of the outer statement would replace it.
                    connection.execute(
                        f"CREATE TRIGGER IF NOT EXISTS tickets_pending_{event} "
                        f"AFTER {event.upper()} ON tickets BEGIN "
                        "INSERT INTO projection_pending(id) SELECT NEW.id WHERE NOT EXISTS "
                        "(SELECT 1 FROM projection_pending WHERE id=NEW.id); END"
                    )
                # Earlier writers left no trace, so check every row once.
                connection.execute("DELETE FROM projection_pending")
                connection.execute("INSERT INTO projection_pending(id) SELECT id FROM tickets")
            connection.execute(
                "DELETE FROM ticket_labels WHERE ticket_id IN (SELECT id FROM projection_pending)"
            )
            cursor = connection.execute(
                "SELECT id, sprint, status, priority, source, queue, position, ticket_json "
                "FROM tickets WHERE id IN (SELECT id FROM projection_pending)"
            )
            while batch := cursor.fetchmany(_REBUILD_BATCH_SIZE):
                cls._write_projections(connection, batch)
            connection.execute("DELETE FROM projection_pending")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    @classmethod
    def _write_projections(cls, connection: sqlite3.Connection, rows) -> None:
        cls._write_routes(connection, rows)
        cls._write_operational(connection, rows)
        cls._write_labels(connection, rows)

    @contextmanager
    def _meta_read_connection(self) -> Iterator[sqlite3.Connection]:
        """Open a read-only WAL snapshot without running PRAGMA or DDL upgrades."""
        if not self.path.exists():
            raise sqlite3.OperationalError("ticket_index_missing")
        with closing(self._connect_routing()) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN")
            yield connection

    @contextmanager
    def _read_connection(
        self,
        *,
        require_operational: bool = False,
        require_labels: bool = False,
    ) -> Iterator[sqlite3.Connection]:
        """Open a consistent read-only WAL snapshot when initialized, else upgrade."""
        if self.path.exists():
            connection: sqlite3.Connection | None = None
            use_ro = False
            try:
                connection = self._connect_routing()
                connection.row_factory = sqlite3.Row
                connection.execute("BEGIN")
                has_tickets = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='tickets'"
                ).fetchone()
                # Check inside the same WAL snapshot as the payload. A late
                # legacy write must not send a read-only request into a repair.
                if has_tickets and not self._usable(connection):
                    raise UnverifiedTicketPayloadError("ticket_index_stale")
                operational_ready = True
                if require_operational:
                    has_op_meta = connection.execute(
                        "SELECT 1 FROM meta WHERE key='operational_version' AND value='1'"
                    ).fetchone()
                    has_op_table = connection.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ticket_operational'"
                    ).fetchone()
                    operational_ready = bool(has_op_meta and has_op_table)
                labels_ready = True
                if require_labels:
                    has_labels_meta = connection.execute(
                        "SELECT 1 FROM meta WHERE key='labels_version' AND value='1'"
                    ).fetchone()
                    has_labels_table = connection.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ticket_labels'"
                    ).fetchone()
                    labels_ready = bool(has_labels_meta and has_labels_table)
                derived = require_operational or require_labels
                use_ro = bool(
                    has_tickets and operational_ready and labels_ready
                    and (not derived or self._projections_current(connection))
                )
            except sqlite3.DatabaseError as exc:
                if connection is not None:
                    connection.close()
                connection = None
                if isinstance(exc, UnverifiedTicketPayloadError) or _is_sqlite_contention(exc):
                    raise
                use_ro = False
            if use_ro and connection is not None:
                try:
                    yield connection
                finally:
                    connection.close()
                return
            if connection is not None:
                connection.close()
        with self._connection() as connection:
            connection.execute("BEGIN")
            if not self._usable(connection):
                raise UnverifiedTicketPayloadError("ticket_index_stale")
            yield connection

    @contextmanager
    def _operational_read_connection(self, *, require_labels: bool = False) -> Iterator[sqlite3.Connection]:
        """Open a consistent read-only WAL snapshot of ticket_operational when ready."""
        with self._read_connection(
            require_operational=True,
            require_labels=require_labels,
        ) as connection:
            yield connection

    def lookup_issue(self, repository: str, issue: int, *, limit: int = 100,
                     after: tuple[int, str] = (-1, ""), summary: bool = False,
                     signature: tuple | None = None) -> list[dict[str, Any]]:
        """Return a bounded page of all revisions, including historical tickets.

        The next cursor is the last result's (position, id). No COUNT or OFFSET
        is needed; callers must not infer uniqueness from a single revision.
        """
        repository = normalize_repository(repository)
        if not repository or type(issue) is not int or issue < 1:
            raise ValueError("ticket_index_issue_identity_invalid")
        return self._route_page("repository=? AND issue=?", [repository, issue], limit, after,
                                summary=summary, signature=signature)

    def queue_page(self, queue: str, state: str, *, repository: str | None = None,
                   limit: int = 100, after: tuple[int, str] = (-1, ""),
                   summary: bool = False, signature: tuple | None = None) -> list[dict[str, Any]]:
        """Select operational work by exact execution state without reading history.

        Waiting, blocked and failed work stays discoverable by its explicit state.
        This is discovery, not a claim or authorization to run a ticket.
        """
        if not queue or not state:
            raise ValueError("ticket_index_queue_filter_required")
        where, values = "queue=? AND state=? AND active=1", [queue, state]
        if repository is not None:
            repository = normalize_repository(repository)
            if not repository:
                raise ValueError("ticket_index_repository_required")
            where += " AND repository=?"
            values.append(repository)
        return self._route_page(where, values, limit, after, summary=summary, signature=signature)

    def _route_page(self, where: str, values: list, limit: int,
                    after: tuple[int, str], *, summary: bool = False,
                    signature: tuple | None = None) -> list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 5000:
            raise ValueError("ticket_index_page_limit_invalid")
        if (not isinstance(after, tuple) or len(after) != 2
                or type(after[0]) is not int or not isinstance(after[1], str)):
            raise ValueError("ticket_index_cursor_invalid")
        context = self._connection() if signature is None else self._routing_connection(signature)
        with context as connection:
            # Keep the routing rows and their payloads in one WAL read snapshot.
            # A concurrent delete/rebuild must not split these SELECTs.
            if signature is None:
                connection.execute("BEGIN")
            rows = connection.execute(
                f"SELECT id, position FROM ticket_routes WHERE {where} "
                "AND (position, id) > (?, ?) ORDER BY position, id LIMIT ?",
                [*values, *after, limit],
            ).fetchall()
            return [{"id": row["id"], "position": row["position"],
                     "ticket": json.loads(connection.execute(
                         "SELECT " + ("summary_json" if summary else "ticket_json")
                         + " FROM tickets WHERE id=?", (row["id"],)
                     ).fetchone()[0])} for row in rows]

    def is_current(self, signature: tuple) -> bool:
        if not self.path.exists():
            return False
        expected = self.serialize_signature(signature)
        try:
            with self._meta_read_connection() as connection:
                row = connection.execute(
                    "SELECT value FROM meta WHERE key='source_signature'"
                ).fetchone()
                if not self._usable(connection):
                    return False
                repaired = self._projections_current(connection)
        except sqlite3.DatabaseError:
            return False
        if not repaired:
            # The source rows are valid, so this needs no rebuild. Another writer
            # may hold the lock; readers of derived rows check the record again.
            try:
                self._connect(timeout=0.25).close()
            except sqlite3.DatabaseError as exc:
                if not _is_sqlite_contention(exc):
                    return False
        return row is not None and row["value"] == expected

    @staticmethod
    def _insert_rebuild_batch(
        connection: sqlite3.Connection,
        batch: list[dict[str, Any]],
    ) -> None:
        connection.executemany(
            """
            INSERT INTO tickets(
                id, sprint, status, priority, source, queue,
                created_at, updated_at, position, ticket_json, summary_json
            ) VALUES(
                :id, :sprint, :status, :priority, :source, :queue,
                :created_at, :updated_at, :position, :ticket_json, :summary_json
            )
            """,
            batch,
        )
        connection.executemany(
            "INSERT INTO dependencies(ticket_id, blocked_by) VALUES(?, ?)",
            (
                (row["id"], dependency)
                for row in batch
                for dependency in row.get("blocked_by", [])
            ),
        )

    def rebuild(
        self,
        records: Iterable[dict[str, Any]],
        signature: tuple,
        *,
        batch_size: int = _REBUILD_BATCH_SIZE,
    ) -> int:
        """Atomically replace the index while retaining one bounded batch.

        Durable Planfile stores can contain hundreds of megabytes of serialized
        tickets.  Materializing the whole iterable here duplicates the object
        graph already produced by the store and makes a disposable rebuild the
        largest memory consumer in the service.
        """
        if batch_size < 1:
            raise ValueError("ticket_index_rebuild_batch_size_invalid")
        rows = iter(records)
        count = 0
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._track_payloads(connection)
            connection.execute("DELETE FROM dependencies")
            connection.execute("DELETE FROM ticket_labels")
            connection.execute("DELETE FROM ticket_operational")
            connection.execute("DELETE FROM tickets")
            while True:
                batch = list(islice(rows, batch_size))
                if not batch:
                    break
                self._insert_rebuild_batch(connection, batch)
                self._write_projections(connection, batch)
                count += len(batch)
                # Release record graphs before constructing the next batch.
                batch.clear()
            connection.execute("DELETE FROM projection_pending")
            self._stamp_payloads(connection)
            connection.execute(
                """
                INSERT INTO meta(key, value) VALUES('source_signature', ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
                """,
                (self.serialize_signature(signature),),
            )
            connection.execute(
                """
                INSERT INTO meta(key, value) VALUES(?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
                """,
                (_SOURCE_INDEXED_AT_NS_KEY, str(time.time_ns())),
            )
            connection.commit()
            try:
                connection.execute("PRAGMA busy_timeout=0")
                connection.execute(
                    f"PRAGMA journal_size_limit={_WAL_JOURNAL_SIZE_LIMIT_BYTES}"
                )
                connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.DatabaseError:
                pass
        return count

    def get_ticket(self, ticket_id: str) -> dict[str, Any] | None:
        if not self.path.exists():
            return None
        with self._read_connection() as connection:
            row = connection.execute(
                "SELECT ticket_json FROM tickets WHERE id=?",
                (ticket_id,),
            ).fetchone()
        return json.loads(row["ticket_json"]) if row is not None else None

    def dag_snapshot(
        self,
        signature: tuple,
        *,
        references: Iterable[str] = (),
        subject_id: str | None = None,
    ) -> dict[str, Any]:
        """Read DAG edges and reference existence without reading ticket_json payloads."""
        refs = sorted({str(item) for item in references if item})
        present_refs: set[str] = set()
        subject_exists = False
        subject_blocked_by: list[str] = []
        with self._dag_connection(signature) as connection:
            for start in range(0, len(refs), 500):
                chunk = refs[start : start + 500]
                placeholders = ",".join("?" for _ in chunk)
                found_rows = connection.execute(
                    f"SELECT id FROM tickets WHERE id IN ({placeholders})",
                    chunk,
                ).fetchall()
                present_refs.update(str(row["id"]) for row in found_rows)
            if subject_id:
                subject_exists = (
                    connection.execute(
                        "SELECT 1 FROM tickets WHERE id=?",
                        (subject_id,),
                    ).fetchone()
                    is not None
                )
                if subject_exists:
                    subject_blocked_by = [
                        str(row["blocked_by"])
                        for row in connection.execute(
                            "SELECT blocked_by FROM dependencies WHERE ticket_id=? ORDER BY rowid",
                            (subject_id,),
                        ).fetchall()
                    ]
            blocked_by_edges = [
                (str(row["ticket_id"]), str(row["blocked_by"]))
                for row in connection.execute(
                    "SELECT ticket_id, blocked_by FROM dependencies"
                ).fetchall()
            ]
            blocks_edges: list[tuple[str, str]] = []
            for row in connection.execute(
                "SELECT id, summary_json FROM tickets WHERE instr(summary_json, '\"blocks\"') > 0",
            ):
                summary = json.loads(row["summary_json"])
                for target in summary.get("blocks") or []:
                    blocks_edges.append((str(target), str(row["id"])))
        return {
            "present_refs": present_refs,
            "subject_exists": subject_exists,
            "subject_blocked_by": subject_blocked_by,
            "blocked_by_edges": blocked_by_edges,
            "blocks_edges": blocks_edges,
            "source": "sqlite_index",
        }

    def apply(
        self,
        *,
        upserts: Iterable[dict[str, Any]] = (),
        deletes: Iterable[str] = (),
        signature: tuple,
    ) -> None:
        """Apply a known-complete store mutation and advance its source signature."""
        rows = list(upserts)
        deleted_ids = list(deletes)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            # A different process may have changed the rows since the store
            # checked their signature. Never certify untouched rows in that case.
            complete = self._payloads_complete(connection)
            if deleted_ids:
                connection.executemany(
                    "DELETE FROM tickets WHERE id=?",
                    [(ticket_id,) for ticket_id in deleted_ids],
                )
            if rows:
                next_position = int(
                    connection.execute(
                        "SELECT COALESCE(MAX(position), -1) + 1 AS value FROM tickets"
                    ).fetchone()["value"]
                )
                existing_positions = {}
                for row in rows:
                    found = connection.execute(
                        "SELECT position FROM tickets WHERE id=?", (row["id"],)
                    ).fetchone()
                    if found is not None:
                        existing_positions[row["id"]] = int(found["position"])
                upsert_values: list[dict[str, Any]] = []
                dep_delete_ids: list[tuple[str]] = []
                dep_insert_rows: list[tuple[str, Any]] = []
                for row in rows:
                    ticket_id = row["id"]
                    if ticket_id in existing_positions:
                        position = existing_positions[ticket_id]
                    else:
                        position = next_position
                        existing_positions[ticket_id] = position
                        next_position += 1
                    values = dict(row)
                    values["position"] = position
                    upsert_values.append(values)
                    dep_delete_ids.append((ticket_id,))
                    for dependency in row.get("blocked_by", []):
                        dep_insert_rows.append((ticket_id, dependency))
                connection.executemany(
                    """
                    INSERT INTO tickets(
                        id, sprint, status, priority, source, queue,
                        created_at, updated_at, position, ticket_json, summary_json
                    ) VALUES(
                        :id, :sprint, :status, :priority, :source, :queue,
                        :created_at, :updated_at, :position, :ticket_json, :summary_json
                    )
                    ON CONFLICT(id) DO UPDATE SET
                        sprint=excluded.sprint,
                        status=excluded.status,
                        priority=excluded.priority,
                        source=excluded.source,
                        queue=excluded.queue,
                        created_at=excluded.created_at,
                        updated_at=excluded.updated_at,
                        ticket_json=excluded.ticket_json,
                        summary_json=excluded.summary_json
                    """,
                    upsert_values,
                )
                connection.executemany(
                    "DELETE FROM ticket_labels WHERE ticket_id=?",
                    dep_delete_ids,
                )
                self._write_projections(connection, upsert_values)
                connection.executemany(
                    "DELETE FROM projection_pending WHERE id=?",
                    dep_delete_ids,
                )
                connection.executemany(
                    "DELETE FROM dependencies WHERE ticket_id=?",
                    dep_delete_ids,
                )
                if dep_insert_rows:
                    connection.executemany(
                        "INSERT INTO dependencies(ticket_id, blocked_by) VALUES(?, ?)",
                        dep_insert_rows,
                    )
            if complete:
                self._stamp_payloads(connection)
            connection.execute(
                """
                INSERT INTO meta(key, value) VALUES('source_signature', ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
                """,
                (self.serialize_signature(signature),),
            )
            connection.execute(
                """
                INSERT INTO meta(key, value) VALUES(?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
                """,
                (_SOURCE_INDEXED_AT_NS_KEY, str(time.time_ns())),
            )
            connection.commit()

    def has_fresh_snapshot(self, max_age_seconds: float) -> bool:
        """Return whether the last atomic projection is recent enough to serve stale.

        The source signature may stop matching while a durable mutation or a
        background rebuild is in progress.  The committed SQLite transaction is
        still a coherent last-known-good snapshot, but only for a bounded window.
        """
        if max_age_seconds < 0 or not self.path.exists():
            return False
        try:
            with self._meta_read_connection() as connection:
                if not self._usable(connection):
                    return False
                rows = connection.execute(
                    "SELECT key, value FROM meta WHERE key IN ('source_signature', ?)",
                    (_SOURCE_INDEXED_AT_NS_KEY,),
                ).fetchall()
            metadata = {row["key"]: row["value"] for row in rows}
            if "source_signature" not in metadata:
                return False
            indexed_at_ns = int(metadata[_SOURCE_INDEXED_AT_NS_KEY])
            age_ns = time.time_ns() - indexed_at_ns
            return 0 <= age_ns <= int(max_age_seconds * 1_000_000_000)
        except (KeyError, OSError, sqlite3.DatabaseError, TypeError, ValueError):
            return False

    @staticmethod
    def _build_filter_sql(
        table: str,
        *,
        sprint: str,
        filters: dict[str, Any],
    ) -> tuple[str, str, list[Any]]:
        from_clause = f"FROM {table} AS t"
        conditions = []
        parameters: list[Any] = []
        label = filters.get("label")
        if label is not None:
            from_clause += " JOIN ticket_labels AS tl ON tl.ticket_id = t.id"
            conditions.append("tl.label=?")
            parameters.append(str(label))
        if sprint != "all":
            conditions.append("t.sprint=?")
            parameters.append(sprint)
        for key in ("status", "priority", "source"):
            value = filters.get(key)
            if value is None:
                continue
            conditions.append(f"t.{key}=?")
            parameters.append(str(getattr(value, "value", value)))
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        return from_clause, where, parameters

    def list_summaries(
        self,
        *,
        sprint: str,
        filters: dict[str, Any],
        offset: int,
        limit: int | None,
    ) -> tuple[list[dict[str, Any]], int]:
        from_clause, where, parameters = self._build_filter_sql(
            "tickets", sprint=sprint, filters=filters,
        )
        with self._read_connection(
            require_labels=filters.get("label") is not None,
        ) as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) AS count {from_clause}{where}",
                    parameters,
                ).fetchone()["count"]
            )
            sql = f"SELECT t.summary_json {from_clause}{where} ORDER BY t.position"
            page_parameters = list(parameters)
            if limit is not None:
                sql += " LIMIT ? OFFSET ?"
                page_parameters.extend((limit, offset))
            elif offset:
                sql += " LIMIT -1 OFFSET ?"
                page_parameters.append(offset)
            rows = connection.execute(sql, page_parameters).fetchall()
        return [json.loads(row["summary_json"]) for row in rows], total

    def list_payloads(
        self,
        *,
        sprint: str,
        filters: dict[str, Any],
        offset: int,
        limit: int | None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Return full ticket payloads without materializing Pydantic models."""
        from_clause, where, parameters = self._build_filter_sql(
            "tickets", sprint=sprint, filters=filters,
        )
        with self._read_connection(
            require_labels=filters.get("label") is not None,
        ) as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) AS count {from_clause}{where}",
                    parameters,
                ).fetchone()["count"]
            )
            sql = f"SELECT t.ticket_json {from_clause}{where} ORDER BY t.position"
            page_parameters = list(parameters)
            if limit is not None:
                sql += " LIMIT ? OFFSET ?"
                page_parameters.extend((limit, offset))
            elif offset:
                sql += " LIMIT -1 OFFSET ?"
                page_parameters.append(offset)
            rows = connection.execute(sql, page_parameters).fetchall()
        return [json.loads(row["ticket_json"]) for row in rows], total

    def render_payloads(
        self,
        *,
        sprint: str,
        filters: dict[str, Any],
        offset: int,
        limit: int | None,
    ) -> tuple[bytes, int, int]:
        """Render a full JSON array directly from stored canonical ticket JSON."""
        from_clause, where, parameters = self._build_filter_sql(
            "tickets", sprint=sprint, filters=filters,
        )
        with self._read_connection(
            require_labels=filters.get("label") is not None,
        ) as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) AS count {from_clause}{where}",
                    parameters,
                ).fetchone()["count"]
            )
            sql = f"SELECT t.ticket_json {from_clause}{where} ORDER BY t.position"
            page_parameters = list(parameters)
            if limit is not None:
                sql += " LIMIT ? OFFSET ?"
                page_parameters.extend((limit, offset))
            elif offset:
                sql += " LIMIT -1 OFFSET ?"
                page_parameters.append(offset)
            cursor = connection.execute(sql, page_parameters)
            body = bytearray(b"[")
            count = 0
            for row in cursor:
                if count:
                    body.extend(b",")
                body.extend(row["ticket_json"].encode("utf-8"))
                count += 1
            body.extend(b"]")
        return bytes(body), total, count

    def render_operational_payloads(
        self,
        *,
        sprint: str,
        filters: dict[str, Any],
        offset: int,
        limit: int | None,
    ) -> tuple[bytes, int, int]:
        """Serve pre-projected queue payloads without scanning ticket_json."""
        from_clause, where, parameters = self._build_filter_sql(
            "ticket_operational", sprint=sprint, filters=filters,
        )
        page_sql = f"SELECT t.operational_json {from_clause}{where} ORDER BY t.position"
        page_parameters = list(parameters)
        if limit is not None:
            page_sql += " LIMIT ? OFFSET ?"
            page_parameters.extend((limit, offset))
        elif offset:
            page_sql += " LIMIT -1 OFFSET ?"
            page_parameters.append(offset)
        require_labels = filters.get("label") is not None
        with self._operational_read_connection(require_labels=require_labels) as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) AS count {from_clause}{where}",
                    parameters,
                ).fetchone()["count"]
            )
            cursor = connection.execute(page_sql, page_parameters)
            body = bytearray(b"[")
            count = 0
            for row in cursor:
                if count:
                    body.extend(b",")
                body.extend(row["operational_json"].encode("utf-8"))
                count += 1
            body.extend(b"]")
        return bytes(body), total, count

    def payload_page_metrics(
        self,
        *,
        sprint: str,
        filters: dict[str, Any],
        offset: int,
        limit: int | None,
    ) -> tuple[int, int, int]:
        """Return total rows, selected rows and exact JSON-array bytes."""
        from_clause, where, parameters = self._build_filter_sql(
            "tickets", sprint=sprint, filters=filters,
        )
        with self._read_connection(
            require_labels=filters.get("label") is not None,
        ) as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) AS count {from_clause}{where}",
                    parameters,
                ).fetchone()["count"]
            )
            sql = f"SELECT t.ticket_json {from_clause}{where} ORDER BY t.position"
            page_parameters = list(parameters)
            if limit is not None:
                sql += " LIMIT ? OFFSET ?"
                page_parameters.extend((limit, offset))
            elif offset:
                sql += " LIMIT -1 OFFSET ?"
                page_parameters.append(offset)
            row = connection.execute(
                "SELECT COUNT(*) AS count, "
                "COALESCE(SUM(LENGTH(CAST(ticket_json AS BLOB))), 0) AS bytes "
                f"FROM ({sql})",
                page_parameters,
            ).fetchone()
        count = int(row["count"])
        array_bytes = int(row["bytes"]) + max(0, count - 1) + 2
        return total, count, array_bytes

    def status(self, signature: tuple | None = None) -> dict[str, Any]:
        if not self.path.exists():
            return {
                "schema": SQLITE_INDEX_SCHEMA,
                "exists": False,
                "current": False,
                "tickets": 0,
                "bytes": 0,
                "path": str(self.path),
            }
        try:
            with self._meta_read_connection() as connection:
                usable = self._usable(connection)
                count = int(
                    connection.execute("SELECT COUNT(*) AS count FROM tickets").fetchone()[
                        "count"
                    ]
                )
                row = connection.execute(
                    "SELECT value FROM meta WHERE key='source_signature'"
                ).fetchone()
            current = (
                usable
                and signature is not None
                and row is not None
                and row["value"] == self.serialize_signature(signature)
            )
            return {
                "schema": SQLITE_INDEX_SCHEMA,
                "exists": True,
                "current": current,
                "tickets": count,
                "bytes": self.path.stat().st_size,
                "path": str(self.path),
            }
        except (OSError, sqlite3.DatabaseError) as exc:
            return {
                "schema": SQLITE_INDEX_SCHEMA,
                "exists": True,
                "current": False,
                "tickets": 0,
                "bytes": 0,
                "path": str(self.path),
                "error": str(exc),
            }

    def reset(self) -> None:
        """Delete only disposable SQLite index files."""
        for path in (
            self.path,
            self.path.with_name(self.path.name + "-wal"),
            self.path.with_name(self.path.name + "-shm"),
        ):
            path.unlink(missing_ok=True)
