"""Build a ticket index beside the store and put it in place of the active one.

A version with a new index layout otherwise rebuilds the index after it starts, and reads wait for
that. The prepared file takes most of this work out of the switch: only later changes remain.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from planfile.core.index_repair import (
    capture_locator_snapshot,
    persist_locator_snapshot,
    reconcile_index,
)
from planfile.core.sqlite_index import (
    _SCHEMA_VERSION,
    SQLITE_INDEX_SCHEMA,
    SQLiteTicketIndex,
    _is_sqlite_contention,
)

LOCK_SECONDS = 5.0
_SIDECARS = ("-wal", "-shm")


class PreparedIndexError(ValueError):
    """Raised when a prepared index cannot be built or must not be installed."""


def _sidecars(path: Path) -> list[Path]:
    return [path.with_name(path.name + suffix) for suffix in _SIDECARS]


def _single_file(path: Path) -> None:
    """Move everything into the database file, so that it can be copied or renamed alone."""
    with closing(sqlite3.connect(path, timeout=LOCK_SECONDS)) as connection:
        mode = connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
    if str(mode).lower() != "delete":
        raise PreparedIndexError(f"The index {path} still has an open journal")


def prepare_index(store: Any, output: Path) -> dict[str, Any]:
    """Build a complete index in ``output``. The active index and the tickets stay as they are.

    Writers may continue. The file records the sources as they were before the build, so that the
    catch-up after the installation reads every later change again.
    """
    output = Path(output).expanduser().resolve()
    if output.exists() or any(path.exists() for path in _sidecars(output)):
        raise PreparedIndexError(f"The file already exists and is kept: {output}")
    if store.base_dir.resolve() in output.parents:
        raise PreparedIndexError("Prepare the index outside the .planfile store")
    index = SQLiteTicketIndex(output)
    try:
        signature = store._ticket_index_signature()
        locations = capture_locator_snapshot(store, signature)
        count = index.rebuild(store._ticket_index_records(), signature)
        if locations is not None:
            persist_locator_snapshot(index, signature, locations)
        _single_file(output)
    except BaseException:
        index.reset()
        raise
    return {
        "path": str(output),
        "tickets": count,
        "bytes": output.stat().st_size,
        "changed_during_build": store._ticket_index_signature() != signature,
    }


def _check(path: Path, revision: Any) -> None:
    """Refuse a file that this version would not use as it is."""
    if not path.is_file():
        raise PreparedIndexError(f"There is no prepared index at {path}")
    if any(sidecar.exists() for sidecar in _sidecars(path)):
        raise PreparedIndexError(f"The prepared index is still in use or incomplete: {path}")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
            meta = dict(connection.execute("SELECT key, value FROM meta").fetchall())
            if meta.get("schema") != SQLITE_INDEX_SCHEMA or meta.get("schema_version") != str(_SCHEMA_VERSION):
                raise PreparedIndexError("The prepared index has another schema version")
            signature = json.loads(meta.get("source_signature", "null"))
            if not isinstance(signature, list) or len(signature) != 5 or signature[4] != revision:
                raise PreparedIndexError("The prepared index has another projection revision")
            if not SQLiteTicketIndex._projections_current(connection):
                raise PreparedIndexError("The derived tables of the prepared index are incomplete")
            result = connection.execute("PRAGMA quick_check").fetchone()[0]
    except (sqlite3.DatabaseError, ValueError) as error:
        if isinstance(error, PreparedIndexError):
            raise
        raise PreparedIndexError(f"The prepared index is not readable: {error}") from error
    if result != "ok":
        raise PreparedIndexError(f"The prepared index is damaged: {result}")


@contextmanager
def _unused(path: Path) -> Iterator[None]:
    """Hold the active index exclusively, which fails while any other connection is open."""
    if not path.exists():
        yield
        return
    with closing(sqlite3.connect(path, timeout=0.25, isolation_level=None)) as connection:
        try:
            # Leaving WAL needs the only connection. It also writes the WAL into the file.
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("BEGIN EXCLUSIVE")
        except sqlite3.DatabaseError as error:
            if _is_sqlite_contention(error):
                raise PreparedIndexError("Another process uses the active index; stop it first") from error
            # A damaged active index has no reader to protect. It is kept like any other.
        yield


def _replace(staged: Path, active: Path) -> Path | None:
    """Put the staged file in place. A second name keeps the previous index."""
    previous = None
    if active.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        previous = active.with_name(f"{active.name}.previous-{stamp}")
        os.link(active, previous)
    for suffix, sidecar in zip(_SIDECARS, _sidecars(active), strict=True):
        if sidecar.exists():
            # Only a damaged or missing index leaves these behind. They must not join the new file.
            os.replace(sidecar, f"{previous or str(active) + '.orphan'}{suffix}")
    os.replace(staged, active)
    return previous


def install_index(store: Any, prepared: Path) -> dict[str, Any]:
    """Catch up a copy of the prepared index and atomically make it the active one.

    ``full_rebuild_expected`` is true when the normal catch-up refused the difference. The next use
    of the store then rebuilds the whole index.
    """
    if not store.ticket_index_enabled():
        raise PreparedIndexError("The store does not use a SQLite index")
    prepared = Path(prepared).expanduser().resolve()
    _check(prepared, store._TICKET_READ_PROJECTION_REVISION)
    active = store._ticket_index_path
    with store.ticket_index_rebuild_lock(timeout_seconds=LOCK_SECONDS):
        staged = SQLiteTicketIndex(active.with_name(f".{active.name}.installing"))
        try:
            with _unused(active):
                pass  # Refuse before the slow part. The check is repeated for the replacement.
            staged.reset()
            shutil.copyfile(prepared, staged.path)
            caught_up = reconcile_index(store, staged)
            _single_file(staged.path)
            with staged.path.open("rb") as stream:
                os.fsync(stream.fileno())
            with store.mutation_lock(timeout_seconds=LOCK_SECONDS), _unused(active):
                previous = _replace(staged.path, active)
        finally:
            staged.reset()
    return {
        "path": str(active),
        "previous": str(previous) if previous else None,
        "tickets": SQLiteTicketIndex(active).status()["tickets"],
        "reconciled": (caught_up or {}).get("reconciled", 0),
        "full_rebuild_expected": caught_up is None,
    }
