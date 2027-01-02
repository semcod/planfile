from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import math
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import time
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from functools import lru_cache
from pathlib import Path
from threading import RLock

import yaml
from pydantic import BaseModel

from planfile.project_paths import (
    OPERATIONAL_RECEIPT_FILENAME,
    ensure_project_root,
    is_operational_store_enabled,
    resolve_git_common_dir,
    resolve_operational_base_dir,
    resolve_primary_project_root,
)

from .evidence_cursor import EvidencePage, read_evidence_page
from .jsonl_tail import OPERATIONS_TAIL_MAX_BYTES, read_jsonl_tail
from .models import TICKET_CONTRACT_VERSION, Ticket
from .models.ticket import PriorityWriteReceipt
from .store_files import StoreFileMixin
from .store_tickets import TicketStoreMixin


@lru_cache(maxsize=256)
def _load_yaml_cached(path_str: str, mtime_ns: int) -> object:
    return yaml.safe_load(Path(path_str).read_text(encoding="utf-8"))


def _read_yaml_file(path: Path) -> object:
    stat = path.stat()
    return _load_yaml_file_cached(path, stat.st_mtime_ns)


def _load_yaml_file_cached(path: Path, mtime_ns: int) -> object:
    return _load_yaml_cached(str(path.resolve()), mtime_ns)


class ImmutableTerminalReopenError(RuntimeError):
    """Raised when an ordinary mutation tries to reactivate done/canceled work."""


class TicketIndexContentionError(RuntimeError):
    """Raised when the disposable index cannot capture a stable snapshot."""


class EvidenceTargetMismatchError(ValueError):
    """The ticket is not the one that the evidence writer observed."""


class TicketUpdatedAtConflictError(RuntimeError):
    """Raised when a ticket changed after the caller observed it."""


class PriorityWriteRequestConflictError(RuntimeError):
    """A retained priority request key was reused with different input."""


class StoreLockTimeoutError(TimeoutError):
    """Contention exceeded the wait budget; the existing owner stays intact."""


class Store(StoreFileMixin, TicketStoreMixin):
    """File-based ticket store using .planfile/ directory."""

    DEFAULT_ARCHIVE_CONFIG = {
        "enabled": True,
        "max_current_tickets": 100,
        "max_current_bytes": 1_000_000,
        "retain_terminal_tickets": 20,
        "retain_terminal_days": 0,
        "terminal_statuses": ["done", "canceled", "failed", "blocked"],
    }
    DEFAULT_STORAGE_CONFIG = {
        "backend": "single-yaml",
        "shard_size": 100,
        "custom_shards": 16,
        "index": "none",
    }
    SPRINT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    IMMUTABLE_TERMINAL_STATUSES = {"done", "canceled"}
    TERMINAL_STATUSES = {"done", "canceled", "failed", "blocked"}
    LOCK_TIMEOUT_SECONDS = 10.0
    TICKET_INDEX_REBUILD_DEFER_BASE_SECONDS = 5.0
    TICKET_INDEX_REBUILD_DEFER_MAX_SECONDS = 60.0

    def __init__(self, directory: str | Path, *, operational: bool | None = None):
        self.project_dir = ensure_project_root(directory)
        self.primary_project_dir = resolve_primary_project_root(self.project_dir)
        self.tracked_base_dir = self.primary_project_dir / ".planfile"
        self.operational_mode = (
            bool(operational)
            if operational is not None
            else is_operational_store_enabled(self.project_dir)
        )
        self._ticket_index_rebuild_deferred_until = 0.0
        self._ticket_index_rebuild_contention_count = 0
        self._ticket_index_signature_cache: tuple[float, tuple, tuple] | None = None
        self._ticket_index_signature_cache_lock = RLock()
        self._bind_base_dir(
            resolve_operational_base_dir(self.project_dir)
            if self.operational_mode
            else (self.project_dir / ".planfile")
        )
        if self.operational_mode:
            self._ensure_operational_store_bootstrapped()

    def _bind_base_dir(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir).resolve()
        self._config_path = self.base_dir / "config.yaml"
        self._sprints_dir = self.base_dir / "sprints"
        self._lock_path = self.base_dir / ".store.lock"
        self._operations_path = self.base_dir / "events" / "operations.jsonl"
        self._forensic_log_path = self.base_dir / "events" / "logs.dsl.txt"
        self._forensic_log_history_dir = self.base_dir / "events" / "history"
        self._forensic_log_date_path = self.base_dir / "events" / ".logs.dsl.date"
        self._forensic_log_receipt_path = self.base_dir / "events" / ".logs.dsl.v1"
        self._evidence_dir = self.base_dir / "evidence"
        self._ticket_index_path = self.base_dir / "index" / "tickets.sqlite3"
        self._ticket_index_invalidation_path = self.base_dir / "index" / "tickets.invalidated"
        self._ticket_index_rebuild_lock_path = self.base_dir / "index" / ".rebuild.lock"
        self._history_locations_path = self.base_dir / "index" / "history-locations.yaml"
        self._operational_receipt_path = self.base_dir / OPERATIONAL_RECEIPT_FILENAME

    def _ensure_operational_store_bootstrapped(self, *, force_reconcile: bool = False) -> dict:
        """Non-destructively seed and recover operational state from tracked .planfile."""
        from filelock import FileLock

        from planfile.core.fastio import _atomic_write_text

        self.base_dir.parent.mkdir(parents=True, exist_ok=True)
        migration_lock = self.base_dir.parent / ".operational-migration.lock"
        with FileLock(str(migration_lock), timeout=self.LOCK_TIMEOUT_SECONDS):
            self.base_dir.mkdir(parents=True, exist_ok=True)
            staging_marker = self.base_dir / ".migration-staging"
            existing_receipt: dict = {}
            if self._operational_receipt_path.is_file():
                try:
                    loaded = json.loads(self._operational_receipt_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        existing_receipt = loaded
                except (OSError, ValueError):
                    existing_receipt = {}

            recovered_interrupted = staging_marker.exists() or (
                bool(existing_receipt) and existing_receipt.get("status") != "ready"
            )
            if (
                not force_reconcile
                and not recovered_interrupted
                and existing_receipt.get("status") == "ready"
                and existing_receipt.get("enabled") is True
                and self._config_path.exists()
            ):
                return existing_receipt

            _atomic_write_text(
                staging_marker,
                json.dumps(
                    {
                        "started_at": datetime.now(timezone.utc).isoformat(),
                        "project_dir": str(self.project_dir),
                    }
                ),
            )
            source_dirs = [
                candidate.resolve()
                for candidate in dict.fromkeys((self.project_dir / ".planfile", self.tracked_base_dir))
                if candidate.is_dir() and candidate.resolve() != self.base_dir
            ]
            backup_dir = self.base_dir / "storage-backups" / "operational-migration"
            for source_dir in source_dirs:
                if not backup_dir.exists():
                    backup_dir.mkdir(parents=True, exist_ok=True)
                    for rel_sub in ("config.yaml", "sprints", "sync"):
                        src_item = source_dir / rel_sub
                        dst_item = backup_dir / rel_sub
                        if src_item.is_file():
                            shutil.copy2(src_item, dst_item)
                        elif src_item.is_dir():
                            shutil.copytree(src_item, dst_item, dirs_exist_ok=True)

                for pattern in ("*.planfile.yaml", "*.planfile.yml"):
                    for cfg_file in source_dir.glob(pattern):
                        dest_cfg = self.base_dir / cfg_file.name
                        if not dest_cfg.exists():
                            shutil.copy2(cfg_file, dest_cfg)

                src_config_path = source_dir / "config.yaml"
                if src_config_path.is_file():
                    src_cfg = yaml.safe_load(src_config_path.read_text(encoding="utf-8")) or {}
                    if not isinstance(src_cfg, dict):
                        src_cfg = {}
                    if not self._config_path.exists():
                        self._write_yaml_atomic(self._config_path, src_cfg, allow_unicode=True)
                    else:
                        dst_cfg = self._read_config()
                        src_next = int(src_cfg.get("next_id", 1) or 1)
                        dst_next = int(dst_cfg.get("next_id", 1) or 1)
                        merged_cfg = {**src_cfg, **dst_cfg}
                        merged_cfg["next_id"] = max(src_next, dst_next)
                        if merged_cfg != dst_cfg:
                            self._write_yaml_atomic(self._config_path, merged_cfg, allow_unicode=True)

                src_sprints = source_dir / "sprints"
                if src_sprints.is_dir():
                    self._sprints_dir.mkdir(parents=True, exist_ok=True)
                    for sprint_file in sorted(src_sprints.glob("*.yaml")):
                        dst_sprint = self._sprints_dir / sprint_file.name
                        if not dst_sprint.exists():
                            shutil.copy2(sprint_file, dst_sprint)
                        else:
                            try:
                                src_data = yaml.safe_load(sprint_file.read_text(encoding="utf-8")) or {}
                                dst_data = yaml.safe_load(dst_sprint.read_text(encoding="utf-8")) or {}
                            except Exception:
                                continue
                            src_root = src_data.get("sprint", src_data) if isinstance(src_data, dict) else {}
                            dst_root = dst_data.get("sprint", dst_data) if isinstance(dst_data, dict) else {}
                            src_tickets = src_root.get("tickets") if isinstance(src_root, dict) else None
                            dst_tickets = dst_root.get("tickets") if isinstance(dst_root, dict) else None
                            if isinstance(src_tickets, dict) and isinstance(dst_tickets, dict):
                                missing = {k: v for k, v in src_tickets.items() if k not in dst_tickets}
                                if missing:
                                    dst_tickets.update(missing)
                                    self._write_yaml_atomic(dst_sprint, dst_data, allow_unicode=True)

                src_sync = source_dir / "sync"
                if src_sync.is_dir():
                    dst_sync = self.base_dir / "sync"
                    dst_sync.mkdir(parents=True, exist_ok=True)
                    for item in sorted(src_sync.iterdir()):
                        if not item.is_file() or item.name.endswith(".lock"):
                            continue
                        dst_item = dst_sync / item.name
                        if not dst_item.exists():
                            shutil.copy2(item, dst_item)
                        elif item.name.endswith(".state.yaml"):
                            try:
                                src_state = yaml.safe_load(item.read_text(encoding="utf-8")) or {}
                                dst_state = yaml.safe_load(dst_item.read_text(encoding="utf-8")) or {}
                            except Exception:
                                continue
                            if isinstance(src_state, dict) and isinstance(dst_state, dict):
                                src_map = src_state.get("ticket_map") or {}
                                dst_map = dst_state.get("ticket_map") or {}
                                if isinstance(src_map, dict) and isinstance(dst_map, dict):
                                    merged_map = {**src_map, **dst_map}
                                    if merged_map != dst_map:
                                        dst_state["ticket_map"] = merged_map
                                        for k in ("schema", "backend", "repository", "repository_id", "repository_aliases"):
                                            if k not in dst_state and k in src_state:
                                                dst_state[k] = src_state[k]
                                        _atomic_write_text(
                                            dst_item,
                                            yaml.safe_dump(dst_state, default_flow_style=False, sort_keys=False),
                                        )

                for rel_file in ("events/operations.jsonl", "index/history-locations.yaml"):
                    src_rel = source_dir / rel_file
                    dst_rel = self.base_dir / rel_file
                    if src_rel.is_file() and not dst_rel.exists():
                        dst_rel.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src_rel, dst_rel)

            staging_marker.unlink(missing_ok=True)
            receipt = {
                "schema": "planfile.operational-store/v1",
                "enabled": True,
                "status": "ready",
                "project_dir": str(self.project_dir),
                "canonical_project_dir": str(self.primary_project_dir),
                "canonical_planfile_dir": str(self.tracked_base_dir),
                "operational_base_dir": str(self.base_dir),
                "recovered_interrupted": bool(recovered_interrupted),
                "backup_dir": str(backup_dir) if backup_dir.exists() else None,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            _atomic_write_text(
                self._operational_receipt_path,
                json.dumps(receipt, indent=2, sort_keys=True) + "\n",
            )
            return receipt

    def enable_operational_intake(self, *, persist_git_config: bool = True) -> dict:
        """Enable repository-bound operational store routing without mutating tracked files."""
        import subprocess

        self.operational_mode = True
        self._bind_base_dir(resolve_operational_base_dir(self.project_dir))
        receipt = self._ensure_operational_store_bootstrapped(force_reconcile=True)
        if not self.is_initialized():
            self.init()
        if persist_git_config and resolve_git_common_dir(self.project_dir) is not None:
            subprocess.run(
                ["git", "-C", str(self.project_dir), "config", "--local", "planfile.operationalStore", "true"],
                capture_output=True,
                check=False,
                text=True,
                timeout=5,
            )
        return receipt

    def rollback_operational_intake(
        self,
        *,
        restore_tracked_files: bool = False,
        persist_git_config: bool = True,
    ) -> dict:
        """Disable operational store routing and optionally export state back to .planfile."""
        import subprocess

        from planfile.core.fastio import _atomic_write_text

        operational_dir = resolve_operational_base_dir(self.project_dir)
        receipt_path = operational_dir / OPERATIONAL_RECEIPT_FILENAME
        if restore_tracked_files and operational_dir.is_dir():
            target_dir = self.project_dir / ".planfile"
            target_dir.mkdir(parents=True, exist_ok=True)
            if (operational_dir / "config.yaml").is_file():
                shutil.copy2(operational_dir / "config.yaml", target_dir / "config.yaml")
            for sub in ("sprints", "sync"):
                src_sub = operational_dir / sub
                if src_sub.is_dir():
                    dst_sub = target_dir / sub
                    dst_sub.mkdir(parents=True, exist_ok=True)
                    for item in sorted(src_sub.iterdir()):
                        if item.is_file() and not item.name.endswith(".lock"):
                            shutil.copy2(item, dst_sub / item.name)

        receipt = {
            "schema": "planfile.operational-store/v1",
            "enabled": False,
            "status": "rolled_back",
            "project_dir": str(self.project_dir),
            "canonical_project_dir": str(self.primary_project_dir),
            "canonical_planfile_dir": str(self.tracked_base_dir),
            "operational_base_dir": str(operational_dir),
            "restored_tracked_files": bool(restore_tracked_files),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        if operational_dir.is_dir():
            _atomic_write_text(receipt_path, json.dumps(receipt, indent=2, sort_keys=True) + "\n")
        if persist_git_config and resolve_git_common_dir(self.project_dir) is not None:
            subprocess.run(
                ["git", "-C", str(self.project_dir), "config", "--local", "planfile.operationalStore", "false"],
                capture_output=True,
                check=False,
                text=True,
                timeout=5,
            )
        self.operational_mode = False
        self._bind_base_dir(self.project_dir / ".planfile")
        return receipt

    def _storage_config(self) -> dict:
        configured = self._read_config().get("storage") or {}
        if not isinstance(configured, dict):
            configured = {}
        result = dict(self.DEFAULT_STORAGE_CONFIG)
        result.update(configured)
        if result.get("backend") not in {"single-yaml", "sharded-yaml"}:
            result["backend"] = "single-yaml"
        if result.get("index") not in {"none", "sqlite"}:
            result["index"] = "none"
        for key in ("shard_size", "custom_shards"):
            try:
                result[key] = max(1, int(result[key]))
            except (TypeError, ValueError):
                result[key] = self.DEFAULT_STORAGE_CONFIG[key]
        result["custom_shards"] = min(result["custom_shards"], 256)
        return result

    def storage_backend(self) -> str:
        """Return the configured physical ticket backend."""
        return str(self._storage_config()["backend"])

    def _uses_sharded_storage(self) -> bool:
        return self.storage_backend() == "sharded-yaml"

    def _sharded_storage(self):
        from planfile.core.sharded_yaml import ShardedYamlStorage

        config = self._storage_config()
        return ShardedYamlStorage(
            self._sprints_dir,
            self._write_yaml_atomic,
            shard_size=config["shard_size"],
            custom_shards=config["custom_shards"],
        )

    def _append_operational_line(self, line: str) -> None:
        """Append one verified SODL event while the caller holds mutation_lock."""
        self._append_operational_lines([line])

    def _append_operational_lines(self, lines: list[str]) -> None:
        """Append verified SODL events with one durable journal flush."""
        from planfile.core.operational_dsl import parse

        rows = []
        events = []
        for line in lines:
            event = parse(line)
            events.append(event)
            rows.append(
                json.dumps(
                    {"schema": event["schema"], "event": event, "dsl": line},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            )
        if not rows:
            return
        self._ensure_forensic_log_projection_unlocked()
        self._append_forensic_events_unlocked(events)
        self._operations_path.parent.mkdir(parents=True, exist_ok=True)
        from planfile.core.allocator_journal import JournalHighwater

        journal_highwater = JournalHighwater(self._operations_path)
        cached_highwater = journal_highwater.current()
        payload = "".join(f"{row}\n" for row in rows)
        with self._operations_path.open("a", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        journal_highwater.appended(cached_highwater, events, len(payload.encode("utf-8")))

    @staticmethod
    def _forensic_event_date(event: dict) -> str:
        value = str(event.get("timestamp") or "")[:10]
        try:
            return datetime.fromisoformat(value).date().isoformat()
        except ValueError:
            return datetime.now(timezone.utc).date().isoformat()

    def _forensic_path_for_date(self, value: str) -> Path:
        today = datetime.now(timezone.utc).date().isoformat()
        if value == today:
            return self._forensic_log_path
        return self._forensic_log_history_dir / f"logs-{value}.dsl.txt"

    @staticmethod
    def _regular_forensic_file(path: Path) -> bool:
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return False
        if not stat.S_ISREG(mode):
            raise ValueError(f"Expected a regular forensic log file at {path}")
        return True

    def _forensic_rotation_needed(self, today: str) -> tuple[bool, str | None]:
        """Return whether to refresh the projection and any verified day to archive."""
        live = self._regular_forensic_file(self._forensic_log_path)
        marker = self._regular_forensic_file(self._forensic_log_date_path)
        if not live or not marker:
            return True, None

        # Read at most one byte past the longest valid line, including CRLF.
        limit = len(today) + len("\r\n")
        try:
            with self._forensic_log_date_path.open("rb") as stream:
                raw = stream.read(limit + 1)
        except FileNotFoundError:
            return True, None
        if len(raw) > limit:
            return True, None
        if raw == f"{today}{os.linesep}".encode("ascii"):
            return False, None

        # Repair damaged markers in place. Never use an unverified path component
        # or move a live log into an archive for an unknown day.
        try:
            recorded = raw.strip().decode("ascii")
            previous = date.fromisoformat(recorded).isoformat()
        except ValueError:
            return True, None
        return True, previous if previous == recorded and previous != today else None

    def _rotate_forensic_log_unlocked(self) -> None:
        today = datetime.now(timezone.utc).date().isoformat()
        refresh, recorded_date = self._forensic_rotation_needed(today)
        if not refresh:
            return
        if recorded_date:
            destination = self._forensic_log_history_dir / f"logs-{recorded_date}.dsl.txt"
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("a", encoding="utf-8") as output:
                with self._forensic_log_path.open("r", encoding="utf-8") as source:
                    shutil.copyfileobj(source, output)
                output.flush()
                os.fsync(output.fileno())
            self._forensic_log_path.unlink()
        self._forensic_log_path.parent.mkdir(parents=True, exist_ok=True)
        self._forensic_log_path.touch(exist_ok=True)
        from planfile.core.fastio import _atomic_write_text

        _atomic_write_text(self._forensic_log_date_path, f"{today}\n")

    def _append_forensic_events_unlocked(self, events: list[dict]) -> None:
        from planfile.core.forensic_log_dsl import serialize as forensic_line

        self._rotate_forensic_log_unlocked()
        grouped: dict[Path, list[str]] = {}
        for event in events:
            path = self._forensic_path_for_date(self._forensic_event_date(event))
            grouped.setdefault(path, []).append(forensic_line(event))
        for path, projected in grouped.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write("".join(f"{line}\n" for line in projected))
                handle.flush()
                os.fsync(handle.fileno())

    def _ensure_forensic_log_projection_unlocked(self) -> None:
        if self._forensic_log_receipt_path.exists():
            self._rotate_forensic_log_unlocked()
            return
        self._rotate_forensic_log_unlocked()
        if self._operations_path.exists():
            batch = []
            with self._operations_path.open("r", encoding="utf-8") as source:
                for raw in source:
                    if not raw.strip():
                        continue
                    try:
                        row = json.loads(raw)
                    except ValueError:
                        continue
                    event = row.get("event") if isinstance(row, dict) else None
                    if isinstance(event, dict):
                        batch.append(event)
                    if len(batch) >= 250:
                        self._append_forensic_events_unlocked(batch)
                        batch.clear()
            if batch:
                self._append_forensic_events_unlocked(batch)
        from planfile.core.fastio import _atomic_write_text

        _atomic_write_text(
            self._forensic_log_receipt_path,
            "schema=planfile.forensic-log-projection/v1\n",
        )

    def ensure_forensic_log_projection(self) -> None:
        """Backfill the compact public log once, then keep it append-only."""
        if self._forensic_log_receipt_path.exists():
            refresh, _ = self._forensic_rotation_needed(datetime.now(timezone.utc).date().isoformat())
            if not refresh:
                return
        with self.mutation_lock():
            self._ensure_forensic_log_projection_unlocked()

    def forensic_log_lines(
        self,
        *,
        date: str | None = None,
        ticket_id: str | None = None,
        event_type: str | None = None,
        limit: int = 500,
    ) -> list[str]:
        """Return a bounded oldest-to-newest slice of the readable log."""
        from collections import deque

        from planfile.core.forensic_log_dsl import parse

        self.ensure_forensic_log_projection()
        selected_date = date or datetime.now(timezone.utc).date().isoformat()
        path = self._forensic_path_for_date(selected_date)
        result: deque[str] = deque(maxlen=max(1, min(int(limit), 5000)))
        try:
            source = path.open("r", encoding="utf-8")
        except FileNotFoundError:
            return []
        with source:
            for raw in source:
                line = raw.rstrip("\r\n")
                if not line:
                    continue
                if ticket_id or event_type:
                    try:
                        record = parse(line)
                    except ValueError:
                        continue
                    if ticket_id and record["ticket_id"] != ticket_id:
                        continue
                    if event_type and record["type"] != event_type:
                        continue
                result.append(line)
        return list(result)

    def forensic_log_days(self) -> list[dict]:
        """Describe every public daily PLOG partition, newest first."""
        self.ensure_forensic_log_projection()
        today = datetime.now(timezone.utc).date().isoformat()
        paths = [(today, self._forensic_log_path)]
        for path in self._forensic_log_history_dir.glob("logs-*.dsl.txt"):
            paths.append((path.name.removeprefix("logs-").removesuffix(".dsl.txt"), path))
        result = []
        for value, path in sorted(paths, reverse=True):
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            result.append({"date": value, "bytes": stat.st_size, "file": path.name})
        return result

    def append_management_event(self, event: dict) -> None:
        """Persist a compact management observation in the same audit stream."""
        from planfile.core.operational_dsl import line as operational_line

        ticket_id = str(event.get("ticket_id") or "-")
        action = str(event.get("action") or event.get("type") or "observe")
        source = str(event.get("source") or event.get("tool") or "planfile.api")
        actor = str(event.get("actor") or event.get("tool") or source)
        ticket = event.get("ticket") if isinstance(event.get("ticket"), dict) else {}
        execution = ticket.get("execution") if isinstance(ticket.get("execution"), dict) else {}
        details = event.get("details") if isinstance(event.get("details"), dict) else {}
        message = str(
            event.get("message")
            or execution.get("last_error")
            or details.get("error")
            or ""
        )
        traced_logic = {
            key: event.get(key, details.get(key))
            for key in (
                "decision",
                "outcome",
                "error",
                "idempotency_key",
            )
            if event.get(key, details.get(key)) not in (None, "", [], {})
        }
        data = {
            "payload": {
                "action": action,
                "name": str(ticket.get("name") or ""),
                "message": message,
                "level": str(event.get("level") or "info"),
                "queue": str(event.get("queue") or execution.get("queue") or "default"),
                "reason": str(event.get("reason") or message),
                "status": str(ticket.get("status") or event.get("status") or "recorded"),
                "execution_state": str(execution.get("state") or ""),
                **traced_logic,
            }
        }
        with self.mutation_lock():
            self._append_operational_line(
                operational_line(
                    timestamp=event.get("created_at"),
                    kind="management",
                    source=source,
                    ticket_id=ticket_id,
                    actor=actor,
                    oql=f"event.{action}",
                    uri=f"planfile://events/{action}/observe",
                    mode="observe",
                    status=str(ticket.get("status") or event.get("status") or "recorded"),
                    correlation_id=str(event.get("correlation_id") or ticket_id),
                    causation_id=str(event.get("causation_id") or "-"),
                    receipt_ref=str(event.get("receipt_ref") or "-"),
                    replayable=False,
                    data=data,
                )
            )

    def _ticket_evidence_path(self, ticket_id: str) -> Path:
        value = str(ticket_id or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
            raise ValueError("evidence_ticket_id_invalid")
        return self._evidence_dir / f"{value}.jsonl"

    def read_ticket_evidence_page(
        self, ticket_id: str, *, cursor: str | None = None, limit: int = 100
    ) -> EvidencePage | None:
        """Read the canonical journal without repairing indexes or projecting evidence."""
        from .claim_receipts import authoritative_store_identity

        path = self._ticket_evidence_path(ticket_id)
        located = self._locate_ticket_source(ticket_id)
        if located is None:
            return None
        created_at = self._updated_at_instant(located[1].get("created_at"))
        return read_evidence_page(
            path,
            store_identity=authoritative_store_identity(self),
            ticket_id=ticket_id,
            created_at=created_at.isoformat() if created_at else "",
            cursor=cursor,
            limit=limit,
        )

    def _ticket_evidence_events(self, ticket_id: str) -> list[dict]:
        path = self._ticket_evidence_path(ticket_id)
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        events = []
        for line in lines:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except (TypeError, ValueError):
                logger = __import__("logging").getLogger("planfile.store")
                logger.warning("skipping invalid evidence event for %s", ticket_id)
                continue
            if isinstance(event, dict):
                events.append(event)
        return events

    @staticmethod
    def _evidence_item_key(item) -> str:
        if not isinstance(item, dict):
            return ""
        return str(
            item.get("idempotency_key")
            or item.get("evidence_id")
            or item.get("execution_id")
            or ""
        )

    def _apply_ticket_evidence_events(self, ticket_data: dict, events: list[dict]) -> dict:
        projected = dict(ticket_data)
        from planfile.core.models.ticket import RUN_EVENT_COLLECTION

        run_events = [
            event["evidence"] for event in events
            if event.get("collection") == RUN_EVENT_COLLECTION and isinstance(event.get("evidence"), dict)
        ]
        if run_events:
            projected[RUN_EVENT_COLLECTION] = [*(projected.get(RUN_EVENT_COLLECTION) or []), *run_events]
            events = [event for event in events if event.get("collection") != RUN_EVENT_COLLECTION]
        # outputs.result is Any-valued; object coercion belongs only to event projection.
        if not events:
            return projected
        outputs = dict(projected.get("outputs") or {})
        result = dict(outputs.get("result") or {})
        notes = list(outputs.get("notes") or [])
        artifacts = list(outputs.get("artifacts") or [])
        # A model dump can end in Z while journal timestamps use +00:00.
        # Compare instants but preserve the winning token as it was recorded.
        latest = projected.get("updated_at")
        latest_instant = self._updated_at_instant(latest)
        for event in events:
            collection = str(event.get("collection") or "")
            evidence = event.get("evidence")
            if not collection or not isinstance(evidence, dict):
                continue
            values = list(result.get(collection) or [])
            key = str(event.get("idempotency_key") or self._evidence_item_key(evidence))
            if key and any(self._evidence_item_key(item) == key for item in values):
                pass
            else:
                values.append(evidence)
                result[collection] = values
            notes = list(dict.fromkeys([*notes, *(str(item) for item in event.get("notes") or [] if str(item))]))
            artifacts = list(dict.fromkeys([*artifacts, *(str(item) for item in event.get("artifacts") or [] if str(item))]))
            timestamp = event.get("timestamp")
            instant = self._updated_at_instant(timestamp)
            if instant is not None and (latest_instant is None or instant > latest_instant):
                latest, latest_instant = timestamp, instant
        if events:
            outputs["result"] = result
            outputs["notes"] = notes
            outputs["artifacts"] = artifacts
            projected["outputs"] = outputs
            if latest:
                projected["updated_at"] = latest
        return projected

    def _cached_sync_mappings(self) -> dict[str, dict]:
        sync_dir = self.base_dir / "sync"
        if not sync_dir.exists():
            return {}
        sig = []
        try:
            entries = sorted(os.scandir(sync_dir), key=lambda e: e.name)
            for entry in entries:
                if entry.name.endswith(".state.yaml") and entry.is_file():
                    stat = entry.stat()
                    sig.append((entry.name, stat.st_mtime_ns, stat.st_size))
        except OSError:
            return {}
        sig_tuple = tuple(sig)
        cached = getattr(self, "_sync_mappings_cache", None)
        if cached is not None and cached[0] == sig_tuple:
            return cached[1]

        mappings: dict[str, dict] = {}
        for item in sig:
            file_name = item[0]
            backend = file_name.removesuffix(".state.yaml")
            file_path = sync_dir / file_name
            try:
                data = _load_yaml_file_cached(file_path, item[1]) or {}
            except Exception:
                continue
            if isinstance(data, dict):
                mappings[backend] = {
                    "repository": data.get("repository"),
                    "ticket_map": {str(k): str(v) for k, v in (data.get("ticket_map") or {}).items()},
                }
        self._sync_mappings_cache = (sig_tuple, mappings)
        return mappings

    def _project_ticket_sync(self, ticket_data: dict) -> dict:
        ticket_id = str(ticket_data.get("id") or "")
        if not ticket_id:
            return ticket_data
        sync_mappings = self._cached_sync_mappings()
        if not sync_mappings:
            return ticket_data
        updated = None
        for backend, info in sync_mappings.items():
            t_map = info.get("ticket_map") or {}
            remote_id = t_map.get(ticket_id)
            if not remote_id:
                continue
            current_sync = (ticket_data.get("sync") or {}).get(backend) or {}
            if not current_sync.get("id"):
                if updated is None:
                    updated = dict(ticket_data)
                    updated["sync"] = dict(ticket_data.get("sync") or {})
                repo = info.get("repository")
                ref = dict(current_sync)
                ref["id"] = str(remote_id)
                if repo:
                    ref.setdefault("repository", repo)
                    if backend == "github" and "url" not in ref:
                        ref["url"] = f"https://github.com/{repo}/issues/{remote_id}"
                        ref.setdefault("key", f"{repo}#{remote_id}")
                updated["sync"][backend] = ref
                if not updated.get("external_id"):
                    updated["external_id"] = str(remote_id)
                if not updated.get("backend"):
                    updated["backend"] = backend
        return updated if updated is not None else ticket_data

    def _project_ticket_evidence(self, ticket_data: dict) -> dict:
        ticket_id = str(ticket_data.get("id") or "")
        ticket_data = self._project_ticket_sync(ticket_data)
        return self._apply_ticket_evidence_events(
            ticket_data,
            self._ticket_evidence_events(ticket_id),
        )

    def _evidence_revision(self) -> tuple:
        # Every ticket list response and index freshness check computes this
        # over thousands of per-ticket files. Path.glob plus Path.stat cost
        # ~125 ms for 4.5k files; one scandir pass returns the same tuple in
        # about a quarter of that.
        revision = []
        try:
            entries = os.scandir(self._evidence_dir)
        except OSError:
            return ()
        with entries:
            for entry in entries:
                if not entry.name.endswith(".jsonl"):
                    continue
                try:
                    stat = entry.stat()
                except OSError:
                    continue
                revision.append((entry.name, stat.st_mtime_ns, stat.st_size))
        revision.sort()
        return tuple(revision)

    def _ticket_evidence_revision(self, ticket_ids) -> tuple:
        """Return evidence revisions only for tickets in one sprint.

        A receipt appended to one active ticket must not invalidate validated
        ticket models for every archived sprint. The global revision remains
        the correct signature for cross-sprint API response caches, while this
        scoped variant keeps model-cache invalidation proportional to the
        sprint that actually changed.
        """
        revision = []
        for ticket_id in ticket_ids:
            try:
                path = self._ticket_evidence_path(str(ticket_id))
                stat = path.stat()
            except (FileNotFoundError, ValueError):
                continue
            revision.append((path.name, stat.st_mtime_ns, stat.st_size))
        return tuple(revision)

    def _append_ticket_evidence_event(self, ticket_id: str, event: dict) -> None:
        path = self._ticket_evidence_path(ticket_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        row = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{row}\n")
            handle.flush()
            os.fsync(handle.fileno())

    def operational_events(
        self,
        *,
        limit: int = 200,
        ticket_id: str | None = None,
        max_bytes: int = OPERATIONS_TAIL_MAX_BYTES,
    ) -> list[dict]:
        """Read the append-only operational journal, newest first.

        The journal only grows, and every caller wants its newest end, so the
        read walks backwards and stops as soon as it has ``limit`` rows. Reading
        forward meant parsing the whole file to return the last few hundred
        rows: on the observed store that was 379 MB and ~170k `json.loads` calls
        per request, on the single-worker event loop that also serves ticket
        writes.

        ``max_bytes`` bounds the walk so a filter that matches nothing recent
        degrades to a short read instead of a full scan; such a query returns
        the matches inside the budget rather than every match in history.
        """
        return read_jsonl_tail(
            self._operations_path,
            limit=max(1, min(int(limit), 5000)),
            max_bytes=max_bytes,
            keep=(
                None
                if not ticket_id
                else lambda row: str((row.get("event") or {}).get("ticket_id") or "") == str(ticket_id)
            ),
        )

    @contextmanager
    def _file_lock(self, path: Path, *, timeout_seconds: float | None = None):
        """Wait a bounded time without replacing locks or reclaiming owners."""
        timeout = self.LOCK_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
        try:
            timeout = float(timeout)
        except (TypeError, ValueError) as error:
            raise ValueError("invalid_lock_timeout") from error
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError("invalid_lock_timeout")
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_file = path.open("a+", encoding="utf-8")
        acquired = False
        try:
            try:
                import fcntl
            except ImportError:
                fcntl = None
            if fcntl is not None:
                deadline = time.monotonic() + timeout
                while True:
                    try:
                        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        acquired = True
                        break
                    except (BlockingIOError, InterruptedError):
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            owner = self._kernel_lock_owner(lock_file.fileno())
                            raise StoreLockTimeoutError(
                                f"planfile_store_lock_timeout path={path} "
                                f"timeout_seconds={timeout:g} owner_pid={owner}; "
                                "inspect the owner and request handoff; do not remove the lock"
                            ) from None
                        time.sleep(min(0.05, remaining))
            yield
        finally:
            try:
                if acquired:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            finally:
                lock_file.close()

    @staticmethod
    def _kernel_lock_owner(descriptor: int) -> str:
        """Best-effort Linux diagnostic, never an ownership-transfer signal."""
        stat = os.fstat(descriptor)
        identity = (os.major(stat.st_dev), os.minor(stat.st_dev), stat.st_ino)
        try:
            with open("/proc/locks", encoding="ascii") as locks:
                for line in locks:
                    fields = line.split()
                    if len(fields) < 6 or fields[1] != "FLOCK":
                        continue
                    major, minor, inode = fields[5].split(":")
                    if (int(major, 16), int(minor, 16), int(inode)) == identity:
                        return str(int(fields[4]))
        except (OSError, ValueError):
            pass
        return "unknown"

    def _sharded_allocator_cache(self):
        cache = getattr(self, "_sharded_allocator_evidence_cache", None)
        if cache is None:
            from planfile.core.sharded_yaml import ShardedAllocatorEvidenceCache

            cache = ShardedAllocatorEvidenceCache(
                self._ticket_index_path.parent / "sharded-allocator-evidence.json"
            )
            self._sharded_allocator_evidence_cache = cache
        return cache

    @contextmanager
    def deduplication_lock(self, label: str | None):
        """Prepare live-key evidence, then select from revalidated sources under lock."""
        from planfile.core.allocator_dedupe import SourceChangedError, live_records
        from planfile.core.allocator_sprints import MAX_LOCKED_REBUILD_BYTES, signature

        prepared = {}
        sharded = self._uses_sharded_storage()
        prefix = self._read_config().get("prefix", "PLF") if sharded else None
        prepared_sharded = (
            self._sharded_allocator_cache().prepare(self._sharded_storage(), prefix)
            if sharded
            else None
        )
        if label and not sharded:
            for source in self._all_sprint_files():
                try:
                    before = signature(source)
                    rows = live_records(source)
                    if signature(source) == before:
                        prepared[str(source)] = (before, rows)
                except (SourceChangedError, FileNotFoundError):
                    # An optimistic read may race a writer. Re-enumerate and
                    # rebuild with the byte limit after acquiring the lock.
                    continue
        if prepared_sharded is not None:
            self._pending_sharded_prepared = (prefix, prepared_sharded)
        try:
            with self.allocation_lock():
                live = []
                if label:
                    if sharded:
                        live_rows, sharded_highwater = self._sharded_allocator_cache().resolve_locked(
                            self._sharded_storage(),
                            prefix,
                            prepared=getattr(self, "_prepared_sharded_allocator_evidence", None),
                            max_rebuild_bytes=MAX_LOCKED_REBUILD_BYTES,
                        )
                        self._resolved_sharded_highwater = (prefix, sharded_highwater)
                        live = [row for row in live_rows if label in row["labels"]]
                    else:
                        # Enumerate again: newly created sources must participate too.
                        for source in self._all_sprint_files():
                            entry = prepared.get(str(source))
                            rows = (entry[1] if entry is not None and signature(source) == entry[0]
                                    else live_records(source, max_rebuild_bytes=MAX_LOCKED_REBUILD_BYTES))
                            live.extend(row for row in rows if label in row["labels"])
                yield live
        finally:
            self._pending_sharded_prepared = None

    @contextmanager
    def allocation_lock(self):
        """Prepare identity evidence before locking, then revalidate on use.

        Only allocation entry points use this context: ordinary updates never
        wait for cold archive parsing. Concurrent source changes are checked
        again by _known_ticket_highwater while the mutation lock is held.
        """
        from planfile.core.allocator_sprints import (
            SourceChangedError,
            signature,
            sprint_highwater,
        )

        prepared = {}
        prepared_sharded = None
        if self._uses_sharded_storage():
            prefix = self._read_config().get("prefix", "PLF")
            pending = getattr(self, "_pending_sharded_prepared", None)
            if pending is not None and pending[0] == prefix:
                prepared_sharded = pending[1]
            else:
                prepared_sharded = self._sharded_allocator_cache().prepare(
                    self._sharded_storage(), prefix
                )
        else:
            prefix = self._read_config().get("prefix", "PLF")
            for source in self._all_sprint_files():
                try:
                    before = signature(source)
                    highest = sprint_highwater(source, prefix)
                    if signature(source) == before:
                        prepared[(str(source), prefix)] = (before, highest)
                except (SourceChangedError, FileNotFoundError):
                    # Re-enumerate and rebuild bounded authoritative evidence
                    # under the lock; an optimistic race is not a reservation.
                    continue
        with self.mutation_lock():
            # Scalar summaries also allow safe allocation when the optional
            # persistent cache cannot be written. Publish only inside the lock.
            self._prepared_allocator_evidence = prepared
            self._prepared_sharded_allocator_evidence = prepared_sharded
            self._resolved_sharded_highwater = None
            try:
                yield
            finally:
                self._prepared_allocator_evidence = {}
                self._prepared_sharded_allocator_evidence = None
                self._resolved_sharded_highwater = None

    @contextmanager
    def mutation_lock(self, *, timeout_seconds: float | None = None):
        """Serialize YAML mutations, failing safely on prolonged contention."""
        with self._file_lock(self._lock_path, timeout_seconds=timeout_seconds):
            self._invalidate_ticket_index_signature_cache()
            try:
                yield
            finally:
                self._invalidate_ticket_index_signature_cache()

    def _write_yaml_atomic(self, path: Path, data: dict, *, allow_unicode: bool = False) -> None:
        from planfile.core.fastio import dump_yaml, write_mirror, write_sprint_native

        # Native kernel: one call renders YAML + mirror and writes both atomically. It returns
        # False (touching nothing) whenever PyYAML must handle the value, so the path below
        # remains the reference implementation.
        if write_sprint_native(path, data, allow_unicode=allow_unicode):
            return

        path.parent.mkdir(parents=True, exist_ok=True)
        content = dump_yaml(data, allow_unicode=allow_unicode)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, path)
            # Stat immediately after our own replace, under mutation_lock() (no other
            # writer can be interleaved here) — pass it through instead of letting
            # write_mirror() re-stat independently later (see its docstring).
            mtime_ns = path.stat().st_mtime_ns
        finally:
            if tmp_path.exists():
                tmp_path.unlink()
        write_mirror(path, data, mtime_ns=mtime_ns)

    def is_initialized(self) -> bool:
        return self._config_path.exists()

    def load_sprint(self, sprint: str) -> dict:
        """Load sprint data from YAML."""
        if self._uses_sharded_storage():
            data = self._sharded_storage().load_sprint(sprint)
        else:
            path = self._sprint_file(sprint)
            data = self._read_yaml_cached(path) or {}
        if not isinstance(data, dict):
            return {}
        sprint_data = data.get("sprint")
        if isinstance(sprint_data, dict):
            return sprint_data
        return data

    def load_backlog(self) -> dict:
        """Load backlog data from YAML."""
        if self._uses_sharded_storage():
            data = self._sharded_storage().load_sprint("backlog")
        else:
            path = self._sprint_file("backlog")
            data = self._read_yaml_cached(path) or {}
        if not isinstance(data, dict):
            return {}
        sprint_data = data.get("sprint")
        if isinstance(sprint_data, dict):
            return sprint_data
        return data

    def save_sprint(self, sprint: str, data: dict) -> None:
        """Merge sprint data back to YAML without dropping concurrent mutations.

        Callers such as external-system sync intentionally hold an in-memory
        snapshot while doing network work.  Replacing the whole sprint with
        that snapshot can erase tickets created after ``load_sprint()``.  The
        mutation lock serializes writers, but it cannot make a stale snapshot
        current, so merge it with a fresh read taken inside the lock.

        Tickets absent from ``data`` are preserved.  Explicit deletion must go
        through ``delete_ticket(s)``.  When the same ticket changed on both
        sides, the record with the newer ``updated_at`` wins; a stale bulk
        save therefore fails closed instead of reverting a newer lifecycle
        transition.

        Fields beside the wrapped ``sprint`` are owned by other producers.
        Preserve them at their original level; a stale snapshot may add a new
        extension but must not overwrite an existing extension from disk.
        """
        self._sprint_file(sprint)  # validate before acquiring the mutation lock
        if self._uses_sharded_storage():
            with self.mutation_lock():
                storage = self._sharded_storage()
                current = storage.load_sprint(sprint)
                incoming = self._exclude_tickets_owned_by_history(sprint, data)
                merged = self._merge_sprint_snapshots(current, incoming)
                storage.write_sprint(sprint, merged)
                self._invalidate_sharded_cache(sprint)
            if sprint == "current":
                self.archive_completed()
            return

        path = self._sprint_file(sprint)
        with self.mutation_lock():
            from planfile.core.fastio import read_yaml_fast

            current = read_yaml_fast(path) or {}
            incoming = self._exclude_tickets_owned_by_history(sprint, data)
            merged = self._merge_sprint_snapshots(current, incoming)
            self._write_yaml_atomic(path, merged, allow_unicode=True)
        if hasattr(self, "_yaml_cache"):
            self._yaml_cache.pop(str(path), None)
        if sprint == "current":
            self.archive_completed()

    @staticmethod
    def _ticket_timestamp(ticket: dict) -> datetime:
        for key in ("updated_at", "created_at"):
            value = ticket.get(key) if isinstance(ticket, dict) else None
            if isinstance(value, datetime):
                parsed = value
            elif isinstance(value, str) and value:
                try:
                    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                except ValueError:
                    continue
            else:
                continue
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        return datetime.min.replace(tzinfo=timezone.utc)

    @classmethod
    def _merge_sprint_snapshots(cls, current: dict, incoming: dict) -> dict:
        """Return a wrapped sprint snapshot that preserves newer disk state."""
        current_root = current.get("sprint", current) if isinstance(current, dict) else {}
        incoming_root = incoming.get("sprint", incoming) if isinstance(incoming, dict) else {}
        current_root = current_root if isinstance(current_root, dict) else {}
        incoming_root = incoming_root if isinstance(incoming_root, dict) else {}

        merged_root = {**current_root, **incoming_root}
        current_tickets = current_root.get("tickets") or {}
        incoming_tickets = incoming_root.get("tickets") or {}
        current_tickets = current_tickets if isinstance(current_tickets, dict) else {}
        incoming_tickets = incoming_tickets if isinstance(incoming_tickets, dict) else {}

        merged_tickets = dict(current_tickets)
        for ticket_id, incoming_ticket in incoming_tickets.items():
            current_ticket = current_tickets.get(ticket_id)
            if (
                isinstance(current_ticket, dict)
                and isinstance(incoming_ticket, dict)
                and cls._ticket_timestamp(current_ticket) > cls._ticket_timestamp(incoming_ticket)
            ):
                continue
            merged_tickets[ticket_id] = incoming_ticket
        merged_root["tickets"] = merged_tickets
        envelope = {}
        # Incoming first, then current: opaque fields have no timestamp/CAS
        # contract here. A bulk ticket save cannot safely replace disk values.
        for snapshot in (incoming, current):
            if isinstance(snapshot, dict) and isinstance(snapshot.get("sprint"), dict):
                envelope.update({key: value for key, value in snapshot.items() if key != "sprint"})
        return {**envelope, "sprint": merged_root}

    def save_backlog(self, data: dict) -> None:
        """Merge backlog data with the same concurrency guarantees as a sprint."""
        self.save_sprint("backlog", data)

    def init(self) -> None:
        """Create the .planfile/ structure from scratch."""
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self._sprints_dir.mkdir(exist_ok=True)
        if not self._config_path.exists():
            self._config_path.write_text(
                yaml.dump(
                    {
                        "project": self.project_dir.name,
                        "prefix": "PLF",
                        "next_id": 1,
                        "archive": dict(self.DEFAULT_ARCHIVE_CONFIG),
                        "storage": dict(self.DEFAULT_STORAGE_CONFIG),
                    }
                ),
                encoding="utf-8",
            )
        if self._uses_sharded_storage():
            storage = self._sharded_storage()
            storage.ensure_sprint(
                "current",
                {"id": "sprint-001", "name": "Sprint 1", "status": "active"},
            )
            storage.ensure_sprint(
                "backlog",
                {"id": "backlog", "name": "Backlog", "status": "active"},
            )
            return
        current = self._sprints_dir / "current.yaml"
        if not current.exists():
            current.write_text(
                yaml.dump(
                    {
                        "sprint": {
                            "id": "sprint-001",
                            "name": "Sprint 1",
                            "status": "active",
                            "tickets": {},
                        }
                    }
                ),
                encoding="utf-8",
            )
        backlog = self._sprints_dir / "backlog.yaml"
        if not backlog.exists():
            backlog.write_text(
                yaml.dump(
                    {
                        "sprint": {
                            "id": "backlog",
                            "name": "Backlog",
                            "status": "active",
                            "tickets": {},
                        }
                    }
                ),
                encoding="utf-8",
            )

    def _read_config(self) -> dict:
        if not self._config_path.exists():
            return {"project": "unknown", "prefix": "PLF", "next_id": 1}
        return yaml.safe_load(self._config_path.read_text()) or {}

    def _write_config(self, config: dict) -> None:
        self._write_yaml_atomic(self._config_path, config)

    def _history_locations(self) -> dict[str, str]:
        """Return the small durable ticket-to-history locator projection."""
        if not self._history_locations_path.exists():
            return {}
        data = self._read_yaml_cached(self._history_locations_path) or {}
        locations = data.get("tickets", {}) if isinstance(data, dict) else {}
        if not isinstance(locations, dict):
            return {}
        return {
            str(ticket_id): str(sprint)
            for ticket_id, sprint in locations.items()
            if self.SPRINT_ID_PATTERN.fullmatch(str(sprint))
        }

    def _record_history_locations_unlocked(self, locations: dict[str, str]) -> None:
        if not locations:
            return
        current = self._history_locations()
        current.update(locations)
        self._write_yaml_atomic(
            self._history_locations_path,
            {
                "schema": "planfile.history-locations/v1",
                "tickets": current,
            },
            allow_unicode=True,
        )

    def _move_history_location_unlocked(self, ticket_id: str, to_sprint: str) -> None:
        """Persist relocation ownership; restore the locator if its write fails."""
        from planfile.core.fastio import mirror_path, read_yaml_fast

        path = self._history_locations_path
        before = deepcopy(read_yaml_fast(path)) if path.exists() else None
        locations = self._history_locations()
        updated = dict(locations)
        if to_sprint.startswith(("history-", "archive-")):
            updated[ticket_id] = to_sprint
        else:
            updated.pop(ticket_id, None)
        if updated == locations:
            return
        data = dict(before or {"schema": "planfile.history-locations/v1"})
        data["tickets"] = updated
        try:
            self._write_yaml_atomic(path, data, allow_unicode=True)
        except Exception:
            if before is not None:
                self._write_yaml_atomic(path, before, allow_unicode=True)
            else:
                path.unlink(missing_ok=True)
                mirror_path(path).unlink(missing_ok=True)
            raise
        finally:
            if hasattr(self, "_yaml_cache"):
                self._yaml_cache.pop(str(path), None)

    def _exclude_tickets_owned_by_history(self, sprint: str, data: dict) -> dict:
        """Prevent a stale bulk snapshot from resurrecting archived tickets."""
        if sprint.startswith(("history-", "archive-")):
            return data
        locations = self._history_locations()
        if not locations or not isinstance(data, dict):
            return data
        root = data.get("sprint", data)
        if not isinstance(root, dict) or not isinstance(root.get("tickets"), dict):
            return data
        filtered = {
            ticket_id: ticket
            for ticket_id, ticket in root["tickets"].items()
            if locations.get(str(ticket_id)) in {None, sprint}
        }
        if len(filtered) == len(root["tickets"]):
            return data
        result = dict(data)
        result_root = dict(root)
        result_root["tickets"] = filtered
        if "sprint" in data:
            result["sprint"] = result_root
        else:
            result = result_root
        return result

    def _next_id_unlocked(self) -> str:
        return self._reserve_ids_unlocked(1)[0]

    def _known_ticket_highwater(self, prefix: str) -> int:
        """Return the highest numeric ID known to storage or its journal.

        The allocator config is intended to be monotonic, but old branches,
        replayed event journals, or external sync state can leave it behind a
        published ticket. Scanning sync state maps, sync receipts, and
        deduplication markers keeps published IDs reserved as well, so a later
        create cannot reuse an identity that already exists on a remote issue
        or in the audit trail.
        """
        pattern = re.compile(rf"^{re.escape(prefix)}-(\d+)$")
        marker_pattern = re.compile(rf"{re.escape(prefix)}-(\d+)")
        highest = 0

        from planfile.core.allocator_sprints import (
            MAX_LOCKED_REBUILD_BYTES,
            signature,
            sprint_highwater,
        )

        if self._uses_sharded_storage():
            resolved_hw = getattr(self, "_resolved_sharded_highwater", None)
            if resolved_hw is not None and resolved_hw[0] == prefix:
                highest = resolved_hw[1]
            else:
                prepared_sharded = getattr(self, "_prepared_sharded_allocator_evidence", None)
                _, highest = self._sharded_allocator_cache().resolve_locked(
                    self._sharded_storage(),
                    prefix,
                    prepared=prepared_sharded,
                    max_rebuild_bytes=(MAX_LOCKED_REBUILD_BYTES if prepared_sharded is not None else None),
                )
        else:
            for source in self._all_sprint_files():
                prepared = getattr(self, "_prepared_allocator_evidence", {}).get((str(source), prefix))
                if prepared is not None and signature(source) == prepared[0]:
                    value = prepared[1]
                else:
                    value = sprint_highwater(source, prefix, max_rebuild_bytes=MAX_LOCKED_REBUILD_BYTES)
                highest = max(highest, value)

        from planfile.core.allocator_journal import JournalHighwater

        highest = max(highest, JournalHighwater(self._operations_path).highwater(prefix))

        sync_dirs = [self.base_dir / "sync"]
        if (
            getattr(self, "operational_mode", False)
            and getattr(self, "tracked_base_dir", None) is not None
            and self.tracked_base_dir.is_dir()
            and self.tracked_base_dir != self.base_dir
        ):
            tracked_cfg_path = self.tracked_base_dir / "config.yaml"
            if tracked_cfg_path.is_file():
                try:
                    tracked_cfg = _read_yaml_file(tracked_cfg_path) or {}
                    if isinstance(tracked_cfg, dict) and tracked_cfg.get("prefix", "PLF") == prefix:
                        highest = max(highest, int(tracked_cfg.get("next_id", 1) or 1) - 1)
                except Exception:
                    pass
            tracked_sprints = self.tracked_base_dir / "sprints"
            if tracked_sprints.is_dir():
                for pattern_glob in ("*.yaml", "archive/*.yaml"):
                    for source in sorted(tracked_sprints.glob(pattern_glob)):
                        try:
                            for match in marker_pattern.finditer(source.read_text(encoding="utf-8")):
                                highest = max(highest, int(match.group(1)))
                        except Exception:
                            pass
            sync_dirs.append(self.tracked_base_dir / "sync")

        for sync_dir in sync_dirs:
            if not sync_dir.exists():
                continue
            try:
                for entry in os.scandir(sync_dir):
                    if entry.name.endswith(".state.yaml") and entry.is_file():
                        try:
                            data = _read_yaml_file(Path(entry.path)) or {}
                        except Exception:
                            continue
                        if isinstance(data, dict):
                            ticket_map = data.get("ticket_map") or {}
                            if isinstance(ticket_map, dict):
                                for key in ticket_map.keys():
                                    match = pattern.fullmatch(str(key))
                                    if match:
                                        highest = max(highest, int(match.group(1)))
                    elif entry.name.endswith(".receipts.jsonl") and entry.is_file():
                        try:
                            with open(entry.path, encoding="utf-8") as f:
                                for line in f:
                                    line = line.strip()
                                    if not line or f"{prefix}-" not in line:
                                        continue
                                    for m in marker_pattern.finditer(line):
                                        highest = max(highest, int(m.group(1)))
                        except Exception:
                            continue
            except OSError:
                pass

        return highest

    def _reserve_ids_unlocked(self, count: int) -> list[str]:
        count = max(0, int(count))
        if count == 0:
            return []
        config = self._read_config()
        prefix = config.get("prefix", "PLF")
        configured_first = int(config.get("next_id", 1))
        first = max(configured_first, self._known_ticket_highwater(prefix) + 1)
        shared = config.get("workspace_allocator")
        if shared:
            from planfile.core.workspace_allocator import WorkspaceAllocator

            first = WorkspaceAllocator.from_config(shared, self.project_dir).reserve(
                prefix, first, count, project=str(self.project_dir)
            )
        ticket_ids = [f"{prefix}-{number:03d}" for number in range(first, first + count)]
        config["next_id"] = first + count
        self._write_config(config)
        return ticket_ids

    def _archive_config(self) -> dict:
        """Return validated automatic-archive settings with safe defaults."""
        configured = self._read_config().get("archive") or {}
        if not isinstance(configured, dict):
            configured = {}
        result = dict(self.DEFAULT_ARCHIVE_CONFIG)
        result.update(configured)
        for key in (
            "max_current_tickets",
            "max_current_bytes",
            "retain_terminal_tickets",
            "retain_terminal_days",
        ):
            try:
                result[key] = max(0, int(result[key]))
            except (TypeError, ValueError):
                result[key] = self.DEFAULT_ARCHIVE_CONFIG[key]
        statuses = result.get("terminal_statuses")
        if not isinstance(statuses, list) or not statuses:
            statuses = self.DEFAULT_ARCHIVE_CONFIG["terminal_statuses"]
        result["terminal_statuses"] = {str(status).lower() for status in statuses}
        result["enabled"] = bool(result.get("enabled", True))
        return result

    @staticmethod
    def _terminal_archive_candidates(
        terminal: list[tuple[datetime, str, dict]],
        config: dict,
        *,
        capacity_triggered: bool,
        now: datetime | None = None,
    ) -> list[tuple[datetime, str, dict]]:
        """Select stale terminal tickets plus any required by the size limits.

        ``retain_terminal_days=0`` moves terminal tickets immediately. Larger
        values retain that many UTC calendar dates including today. Count
        retention only applies to capacity-driven rotation and never keeps stale
        work in the operational sprint indefinitely.
        """
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        retention_days = config["retain_terminal_days"]
        if retention_days == 0:
            selected_ids = {ticket_id for _, ticket_id, _ in terminal}
        else:
            cutoff_date = current.astimezone(timezone.utc).date() - timedelta(
                days=retention_days - 1
            )
            selected_ids = {
                ticket_id
                for timestamp, ticket_id, _ in terminal
                if timestamp.date() < cutoff_date
            }
        if capacity_triggered:
            move_count = max(0, len(terminal) - config["retain_terminal_tickets"])
            selected_ids.update(ticket_id for _, ticket_id, _ in terminal[:move_count])
        return [item for item in terminal if item[1] in selected_ids]

    @staticmethod
    def _ticket_archive_timestamp(ticket: dict) -> datetime:
        """Choose the best stable timestamp for ordering and archive naming."""
        execution = ticket.get("execution")
        values = []
        if isinstance(execution, dict):
            values.append(execution.get("finished_at"))
        values.extend((ticket.get("updated_at"), ticket.get("created_at")))
        for value in values:
            if isinstance(value, datetime):
                parsed = value
            elif isinstance(value, str) and value:
                try:
                    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                except ValueError:
                    continue
            else:
                continue
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        return datetime.now(timezone.utc)

    def archive_completed(self, *, force: bool = False) -> dict:
        """Move stale terminal tickets into daily history files.

        Terminal tickets from prior UTC dates are rotated even below the current
        sprint limits. Size and count limits can rotate additional terminal work
        while retaining the configured number of recent entries. The operation is
        serialized with all other store mutations and is idempotent after an
        interrupted multi-file write. ``force`` applies count retention immediately
        without weakening the terminal-status guard.
        """
        with self.mutation_lock():
            # The index check scans all sources, so it runs only when tickets will move.
            index_was_current = []
            report = self._archive_completed_unlocked(
                force=force, before_move=lambda: index_was_current.append(self._begin_index_mutation())
            )
            moved = report.pop("_moved", None)
            if moved:
                self._finish_index_mutation(index_was_current[0], moved=moved)
            return report

    def _archive_completed_unlocked(self, *, force: bool = False, before_move=None) -> dict:
        if self._uses_sharded_storage():
            return self._archive_completed_sharded_unlocked(force=force, before_move=before_move)

        from planfile.core.fastio import read_yaml_fast

        config = self._archive_config()
        current_file = self._sprint_file("current")
        report = {
            "triggered": False,
            "archived": 0,
            "remaining": 0,
            "archive_files": [],
        }
        if not config["enabled"] or not current_file.exists():
            return report

        data = read_yaml_fast(current_file) or {}
        sprint_data = data.get("sprint", data)
        tickets = sprint_data.get("tickets") or {}
        if not isinstance(tickets, dict):
            return report
        report["remaining"] = len(tickets)

        over_count = (
            config["max_current_tickets"] > 0 and len(tickets) > config["max_current_tickets"]
        )
        try:
            current_size = current_file.stat().st_size
        except OSError:
            current_size = 0
        over_size = config["max_current_bytes"] > 0 and current_size > config["max_current_bytes"]
        terminal = [
            (self._ticket_archive_timestamp(ticket), ticket_id, ticket)
            for ticket_id, ticket in tickets.items()
            if isinstance(ticket, dict)
            and str(ticket.get("status", "")).lower() in config["terminal_statuses"]
        ]
        terminal.sort(key=lambda item: (item[0], item[1]))
        selected = self._terminal_archive_candidates(
            terminal,
            config,
            capacity_triggered=force or over_count or over_size,
        )
        if not selected:
            return report
        if before_move is not None:
            before_move()
        report["triggered"] = True

        archive_data: dict[Path, dict] = {}
        moved_ids: list[str] = []
        moved: dict[str, tuple[dict, str]] = {}
        for timestamp, ticket_id, ticket in selected:
            archive_name = f"history-{timestamp:%Y-%m-%d}"
            archive_file = self._sprint_file(archive_name)
            archive = archive_data.get(archive_file)
            if archive is None:
                archive = read_yaml_fast(archive_file) if archive_file.exists() else None
                archive = archive or {
                    "sprint": {
                        "id": archive_name,
                        "name": f"History {timestamp:%Y-%m-%d}",
                        "status": "archived",
                        "tickets": {},
                    }
                }
                archive_data[archive_file] = archive
            archive_sprint = archive.get("sprint", archive)
            archive_tickets = archive_sprint.setdefault("tickets", {})
            archived_ticket = dict(ticket)
            archived_ticket["sprint"] = archive_name
            # Overwrite makes a retry safe if a process stopped after writing the
            # archive but before removing the same ticket from current.yaml.
            archive_tickets[ticket_id] = archived_ticket
            moved_ids.append(ticket_id)
            moved[ticket_id] = (archived_ticket, archive_name)

        # Write destinations first: interruption can temporarily duplicate data,
        # but can never lose a ticket. A later run removes any duplicates safely.
        for archive_file, archive in archive_data.items():
            self._write_yaml_atomic(archive_file, archive, allow_unicode=True)
            if hasattr(self, "_yaml_cache"):
                self._yaml_cache.pop(str(archive_file), None)
        self._record_history_locations_unlocked(
            {
                ticket_id: f"history-{timestamp:%Y-%m-%d}"
                for timestamp, ticket_id, _ in selected
            }
        )
        for ticket_id in moved_ids:
            tickets.pop(ticket_id, None)
        self._write_yaml_atomic(current_file, data, allow_unicode=True)
        if hasattr(self, "_yaml_cache"):
            self._yaml_cache.pop(str(current_file), None)

        report["archived"] = len(moved_ids)
        report["_moved"] = moved
        report["remaining"] = len(tickets)
        report["archive_files"] = [path.stem for path in sorted(archive_data)]
        return report

    def _archive_completed_sharded_unlocked(self, *, force: bool = False, before_move=None) -> dict:
        storage = self._sharded_storage()
        config = self._archive_config()
        report = {
            "triggered": False,
            "archived": 0,
            "remaining": 0,
            "archive_files": [],
        }
        if not config["enabled"] or "current" not in storage.sprint_ids():
            return report

        data = storage.load_sprint("current")
        sprint_data = data.get("sprint", data)
        tickets = sprint_data.get("tickets") or {}
        if not isinstance(tickets, dict):
            return report
        report["remaining"] = len(tickets)
        over_count = (
            config["max_current_tickets"] > 0
            and len(tickets) > config["max_current_tickets"]
        )
        over_size = (
            config["max_current_bytes"] > 0
            and storage.sprint_size("current") > config["max_current_bytes"]
        )
        terminal = [
            (self._ticket_archive_timestamp(ticket), ticket_id, ticket)
            for ticket_id, ticket in tickets.items()
            if isinstance(ticket, dict)
            and str(ticket.get("status", "")).lower() in config["terminal_statuses"]
        ]
        terminal.sort(key=lambda item: (item[0], item[1]))
        selected = self._terminal_archive_candidates(
            terminal,
            config,
            capacity_triggered=force or over_count or over_size,
        )
        if not selected:
            return report
        if before_move is not None:
            before_move()
        report["triggered"] = True

        archives: dict[str, dict] = {}
        moved_ids = []
        moved: dict[str, tuple[dict, str]] = {}
        for timestamp, ticket_id, ticket in selected:
            archive_name = f"history-{timestamp:%Y-%m-%d}"
            archive = archives.get(archive_name)
            if archive is None:
                if archive_name in storage.sprint_ids():
                    archive = storage.load_sprint(archive_name)
                else:
                    archive = {
                        "sprint": {
                            "id": archive_name,
                            "name": f"History {timestamp:%Y-%m-%d}",
                            "status": "archived",
                            "tickets": {},
                        }
                    }
                archives[archive_name] = archive
            archive_root = archive.get("sprint", archive)
            archived_ticket = dict(ticket)
            archived_ticket["sprint"] = archive_name
            archive_root.setdefault("tickets", {})[ticket_id] = archived_ticket
            moved_ids.append(ticket_id)
            moved[ticket_id] = (archived_ticket, archive_name)

        for archive_name, archive in archives.items():
            storage.write_sprint(archive_name, archive)
            self._invalidate_sharded_cache(archive_name)
        self._record_history_locations_unlocked(
            {
                ticket_id: f"history-{timestamp:%Y-%m-%d}"
                for timestamp, ticket_id, _ in selected
            }
        )
        for ticket_id in moved_ids:
            tickets.pop(ticket_id, None)
        storage.write_sprint("current", data)
        self._invalidate_sharded_cache("current")

        report["archived"] = len(moved_ids)
        report["_moved"] = moved
        report["remaining"] = len(tickets)
        report["archive_files"] = sorted(archives)
        return report

    def next_id(self) -> str:
        with self.allocation_lock():
            return self._next_id_unlocked()

    # --- Override base_dir for StoreFileMixin ---
    def _sprint_file(self, sprint: str) -> Path:
        if not self.SPRINT_ID_PATTERN.fullmatch(str(sprint)):
            raise ValueError(f"invalid_sprint_id:{sprint}")
        return self._sprints_dir / f"{sprint}.yaml"

    @staticmethod
    def _sprint_sort_key(sprint: str) -> tuple[int, str]:
        """Keep operational data ahead of potentially large history scans."""
        if sprint == "current":
            return 0, sprint
        if sprint == "backlog":
            return 1, sprint
        if sprint.startswith(("history-", "archive-")):
            return 3, sprint
        return 2, sprint

    def _all_sprint_files(self) -> list[Path]:
        return sorted(
            self._sprints_dir.glob("*.yaml"),
            key=lambda path: self._sprint_sort_key(path.stem),
        )

    def _all_sprint_ids(self) -> list[str]:
        if self._uses_sharded_storage():
            return sorted(
                self._sharded_storage().sprint_ids(),
                key=self._sprint_sort_key,
            )
        return [path.stem for path in self._all_sprint_files()]

    def ticket_records(self, sprint: str = "all"):
        """Yield raw ticket dictionaries for bounded identity checks.

        Create-time deduplication only needs status and labels. Avoid building
        thousands of Pydantic models while holding the cross-process mutation
        lock.
        """
        for sprint_id in (self._all_sprint_ids() if sprint == "all" else [sprint]):
            root = self.load_sprint(sprint_id)
            if not isinstance(root, dict):
                continue
            raw_tickets = root.get("tickets")
            tickets_dict = raw_tickets if isinstance(raw_tickets, dict) else {}
            has_records = False
            for ticket_id, record in tickets_dict.items():
                if isinstance(record, dict):
                    has_records = True
                    if "id" not in record:
                        record = dict(record, id=str(ticket_id))
                    yield record
            if not has_records and isinstance(root.get("tasks"), list):
                for idx, task in enumerate(root["tasks"], 1):
                    if isinstance(task, dict):
                        rec = dict(task)
                        if "id" not in rec:
                            rec["id"] = f"TSK-{idx:03d}"
                        yield rec

    def _sprint_storage_files(self, sprint: str) -> list[Path]:
        self._sprint_file(sprint)  # validate
        if self._uses_sharded_storage():
            return self._sharded_storage().storage_files(sprint)
        path = self._sprint_file(sprint)
        return [path] if path.exists() else []

    def sprint_signature(self, sprint: str) -> tuple:
        """Return a cache signature for one logical sprint or all sprints."""
        sharded = self._uses_sharded_storage()
        if not sharded:
            sprint_ids = self._all_sprint_ids() if sprint == "all" else [sprint]
            signature = []
            for sprint_id in sprint_ids:
                path = self._sprint_file(sprint_id)
                try:
                    stat = path.stat()
                except FileNotFoundError:
                    signature.append((sprint_id, "<missing>", -1, -1))
                else:
                    signature.append((sprint_id, str(path), stat.st_mtime_ns, stat.st_size))
            return tuple(signature)

        storage = self._sharded_storage()
        sprint_ids = (
            sorted(storage.sprint_ids(), key=self._sprint_sort_key)
            if sprint == "all"
            else [sprint]
        )
        signature = []
        for sprint_id in sprint_ids:
            self._sprint_file(sprint_id)  # validate
            sprint_dir = storage.sprint_dir(sprint_id)
            try:
                with os.scandir(sprint_dir) as entries:
                    listed = list(entries)
            except OSError:
                listed = []
            metadata_entry = None
            manifest_entry = None
            shard_entries = []
            for entry in listed:
                name = entry.name
                if name == "metadata.yaml":
                    metadata_entry = entry
                elif name == "manifest.json":
                    manifest_entry = entry
                elif name.startswith("tickets-") and name.endswith(".yaml"):
                    shard_entries.append(entry)
            shard_entries.sort(key=lambda item: item.name)
            ordered = (
                ([metadata_entry] if metadata_entry is not None else [])
                + shard_entries
                + ([manifest_entry] if manifest_entry is not None else [])
            )
            sprint_rows = []
            for entry in ordered:
                try:
                    stat = entry.stat()
                except FileNotFoundError:
                    continue
                sprint_rows.append((sprint_id, entry.path, stat.st_mtime_ns, stat.st_size))
            if not sprint_rows:
                signature.append((sprint_id, "<missing>", -1, -1))
            else:
                signature.extend(sprint_rows)
        return tuple(signature)

    def list_sprint_summaries(self) -> list[dict]:
        if self._uses_sharded_storage():
            storage = self._sharded_storage()
            return [storage.summary(sprint) for sprint in storage.sprint_ids()]
        result = []
        from planfile.core.fastio import read_yaml_fast

        for sprint_file in self._all_sprint_files():
            data = read_yaml_fast(sprint_file) or {}
            sprint = data.get("sprint", data)
            tickets = sprint.get("tickets", {}) if isinstance(sprint, dict) else {}
            declared_id = sprint.get("id") if isinstance(sprint, dict) else None
            metadata = {
                key: value
                for key, value in sprint.items()
                if key not in {"id", "tickets"}
            } if isinstance(sprint, dict) else {}
            if declared_id and declared_id != sprint_file.stem:
                metadata["declared_id"] = declared_id
            result.append(metadata | {"id": sprint_file.stem, "ticket_count": len(tickets)})
        return result

    def create_sprint(self, sprint: str, metadata: dict) -> dict:
        """Create an empty logical sprint in the configured backend."""
        self._sprint_file(sprint)  # validate
        with self.mutation_lock():
            if sprint in self._all_sprint_ids():
                raise ValueError(f"sprint_exists:{sprint}")
            root = {"id": sprint, **metadata, "tickets": {}}
            if self._uses_sharded_storage():
                self._sharded_storage().ensure_sprint(sprint, root)
            else:
                self._write_yaml_atomic(
                    self._sprint_file(sprint),
                    {"sprint": root},
                    allow_unicode=True,
                )
        return {key: value for key, value in root.items() if key != "tickets"} | {
            "ticket_count": 0
        }

    def _invalidate_sharded_cache(self, sprint: str) -> None:
        cache = getattr(self, "_ticket_model_cache", None)
        if cache is not None:
            cache.pop(f"sharded:{sprint}", None)

    def ticket_index_enabled(self) -> bool:
        return self._storage_config().get("index") == "sqlite"

    def _sqlite_ticket_index(self):
        from planfile.core.sqlite_index import SQLiteTicketIndex

        return SQLiteTicketIndex(self._ticket_index_path, require_full_payloads=True)

    def _history_locations_signature(self):
        try:
            locator_stat = self._history_locations_path.stat()
            locator_signature = (locator_stat.st_mtime_ns, locator_stat.st_size)
        except FileNotFoundError:
            locator_signature = None
        return locator_signature

    def _ticket_index_signature(self) -> tuple:
        return (
            self.sprint_signature("all"),
            self._evidence_revision(),
            self._history_locations_signature(),
            self._ticket_index_invalidation_revision(),
            self._TICKET_READ_PROJECTION_REVISION,
        )

    def _ticket_index_invalidation_revision(self) -> str | None:
        """Read the cross-process token without opening the contended database."""
        try:
            return self._ticket_index_invalidation_path.read_text(encoding="ascii")
        except FileNotFoundError:
            return None

    @staticmethod
    def _ticket_index_signature_cache_seconds() -> float:
        """Bound source-signature reuse during a concurrent API read burst."""
        try:
            configured = float(
                os.environ.get("PLANFILE_TICKET_INDEX_SIGNATURE_CACHE_SECONDS", "0.25")
            )
        except (TypeError, ValueError):
            configured = 0.25
        return max(0.0, min(configured, 3.0))

    def _cached_ticket_index_signature(self) -> tuple:
        """Coalesce expensive filesystem scans without hiding local mutations.

        A large store may contain thousands of evidence files. FastAPI executes
        synchronous reads in parallel, so scanning that tree independently in
        every worker amplifies one dashboard refresh into CPU and I/O
        starvation. The mutation lock invalidates this process-local snapshot
        before and after every write; the short TTL bounds observation of
        changes made by another process.
        """
        now = time.monotonic()
        probe = self._ticket_index_signature_cache_probe()
        with self._ticket_index_signature_cache_lock:
            cached = self._ticket_index_signature_cache
            if (
                cached is not None
                and cached[2] == probe
                and now - cached[0] <= self._ticket_index_signature_cache_seconds()
            ):
                return cached[1]
            signature = self._ticket_index_signature()
            self._ticket_index_signature_cache = (time.monotonic(), signature, probe)
            return signature

    def _ticket_index_signature_cache_probe(self) -> tuple:
        """Cheaply detect the active-queue edits that must never wait for TTL."""
        try:
            evidence_dir_mtime = self._evidence_dir.stat().st_mtime_ns
        except OSError:
            evidence_dir_mtime = -1
        return (
            self.sprint_signature("current"),
            evidence_dir_mtime,
            self._history_locations_signature(),
            self._ticket_index_invalidation_revision(),
        )

    def _invalidate_ticket_index_signature_cache(self) -> None:
        with self._ticket_index_signature_cache_lock:
            self._ticket_index_signature_cache = None

    def _ticket_index_records(self):
        from planfile.core.fastio import read_yaml_fast

        storage = self._sharded_storage() if self._uses_sharded_storage() else None

        def read_tickets(sprint):
            snapshot = (
                storage.load_sprint(sprint)
                if storage is not None
                else read_yaml_fast(self._sprint_file(sprint)) or {}
            )
            root = snapshot.get("sprint", snapshot)
            return root.get("tickets") or {} if isinstance(root, dict) else {}

        # Validate locator targets once per sprint, retaining only IDs. A stale
        # locator must not hide a ticket that the exact-source fallback finds.
        locations = self._history_locations()
        preferred = {}
        by_sprint = {}
        for ticket_id, sprint in locations.items():
            by_sprint.setdefault(sprint, set()).add(ticket_id)
        for sprint, ids in by_sprint.items():
            records = read_tickets(sprint)
            for ticket_id in ids:
                if records.get(ticket_id) is not None:
                    preferred[ticket_id] = sprint
        seen = set()
        position = 0
        for sprint_id in self._all_sprint_ids():
            for ticket_id, raw in read_tickets(sprint_id).items():
                if ticket_id in seen:
                    continue
                if sprint_id != "current" and preferred.get(ticket_id, sprint_id) != sprint_id:
                    continue
                if isinstance(raw, dict) and "id" not in raw:
                    raw = dict(raw, id=str(ticket_id))
                ticket = self._ticket_from_data(raw)
                if ticket is None:
                    continue
                seen.add(ticket_id)
                yield self._ticket_index_record(ticket, sprint_id, position)
                position += 1

    @staticmethod
    def _ticket_index_record(ticket: Ticket, sprint: str, position: int = 0) -> dict:
        summary_fields = {
            "id",
            "name",
            "contract_version",
            "status",
            "priority",
            "sprint",
            "labels",
            "blocked_by",
            "external_blocked_by",
            "blocks",
            "parent",
            "children",
            "group",
            "executor",
            "execution",
            "created_at",
            "updated_at",
        }
        full = ticket.model_dump(mode="json", exclude_none=True)
        summary = ticket.model_dump(
            mode="json",
            exclude_none=True,
            include=summary_fields,
        )
        execution = full.get("execution") or {}
        source = full.get("source") or {}
        return {
            "id": ticket.id,
            "sprint": sprint,
            "status": str(full.get("status") or ""),
            "priority": str(full.get("priority") or "normal"),
            "source": source.get("tool") if isinstance(source, dict) else None,
            "queue": (
                str(execution.get("queue") or "default")
                if isinstance(execution, dict)
                else "default"
            ),
            "created_at": str(full.get("created_at") or ""),
            "updated_at": str(full.get("updated_at") or ""),
            "position": position,
            "ticket_json": json.dumps(
                full,
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            "summary_json": json.dumps(
                summary,
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            "blocked_by": list(full.get("blocked_by") or []),
        }

    def _begin_index_mutation(self) -> bool:
        if not self.ticket_index_enabled():
            return False
        signature = self._ticket_index_signature()
        return self._sqlite_ticket_index().is_current(signature)

    def _finish_index_mutation(
        self,
        was_current: bool,
        *,
        upserts: list[tuple[Ticket, str]] | None = None,
        deletes: list[str] | None = None,
        moved: dict[str, tuple[dict, str]] | None = None,
    ) -> None:
        """Apply one committed mutation to the index.

        ``moved`` holds the tickets that the same mutation archived. Without them the
        index stayed stale after every completion, until the next background repair.
        """
        if not was_current:
            return
        moved = moved or {}
        records = [
            self._ticket_index_record(ticket, sprint)
            for ticket, sprint in (upserts or [])
            if ticket.id not in moved
        ]
        deletes = list(deletes or [])
        for ticket_id, (payload, sprint) in moved.items():
            # The same rule as in a rebuild: a payload that is not a valid ticket has no row.
            archived = self._ticket_from_data({"id": str(ticket_id), **payload})
            if archived is None:
                deletes.append(ticket_id)
            else:
                records.append(self._ticket_index_record(archived, sprint))
        try:
            self._sqlite_ticket_index().apply(
                upserts=records,
                deletes=deletes,
                signature=self._ticket_index_signature(),
            )
        except sqlite3.OperationalError as exc:
            # All callers have already committed authoritative files. Only
            # BUSY/LOCKED in this disposable projection may be deferred; other
            # errors and failures before the source write still propagate.
            from planfile.core.sqlite_index import _is_sqlite_contention

            if not _is_sqlite_contention(exc):
                raise
            from planfile.core.fastio import _atomic_write_text

            # A process-local cache reset alone leaves another worker's cached
            # signature looking current until its TTL expires. This atomic
            # token invalidates every worker, even for historical/evidence
            # edits that do not change the cheap current-sprint probe. Never
            # advance SQLite metadata or delete another writer's lock.
            _atomic_write_text(self._ticket_index_invalidation_path, os.urandom(16).hex())
            self._invalidate_ticket_index_signature_cache()
            logging.getLogger(__name__).warning(
                "ticket_index_update_deferred: durable mutation committed; "
                "SQLite projection stale (%s)", exc,
            )

    def ensure_ticket_index(self, *, force: bool = False) -> dict:
        """Ensure the disposable SQLite projection matches durable sources."""
        index = self._sqlite_ticket_index()
        if not (force or self.ticket_index_enabled()):
            return index.status()
        if not force and time.monotonic() < self._ticket_index_rebuild_deferred_until:
            raise TicketIndexContentionError(
                "ticket_index_rebuild_deferred_after_source_contention"
            )
        signature = self._ticket_index_signature()
        if not force and index.is_current(signature):
            return index.status(signature) | {"rebuilt": False}
        with self.ticket_index_rebuild_lock():
            signature = self._ticket_index_signature()
            if not force and index.is_current(signature):
                return index.status(signature) | {"rebuilt": False}
            if not force:
                from planfile.core.index_repair import reconcile_index

                try:
                    repaired = reconcile_index(self, index)
                except sqlite3.DatabaseError:
                    repaired = None
                if repaired is not None and repaired.get("current"):
                    self._reset_ticket_index_rebuild_deferral()
                    return repaired
            return self._rebuild_ticket_index_unlocked(index, force=force)

    def _reset_ticket_index_rebuild_deferral(self) -> None:
        self._ticket_index_rebuild_deferred_until = 0.0
        self._ticket_index_rebuild_contention_count = 0

    def _defer_ticket_index_rebuild(self) -> float:
        self._ticket_index_rebuild_contention_count += 1
        exponent = min(self._ticket_index_rebuild_contention_count - 1, 8)
        delay = min(
            self.TICKET_INDEX_REBUILD_DEFER_BASE_SECONDS * (2**exponent),
            self.TICKET_INDEX_REBUILD_DEFER_MAX_SECONDS,
        )
        self._ticket_index_rebuild_deferred_until = time.monotonic() + delay
        return delay

    def require_current_ticket_index(self, *, signature: tuple | None = None) -> dict:
        """Validate the projection without rebuilding it on the caller's thread.

        Latency-sensitive API reads use this guard.  A stale projection is a
        maintenance condition, not permission for an arbitrary GET request to
        parse the complete durable archive.
        """
        index = self._sqlite_ticket_index()
        if not self.ticket_index_enabled():
            raise TicketIndexContentionError("ticket_index_disabled")
        if signature is None:
            signature = self._cached_ticket_index_signature()
        if not index.is_current(signature):
            raise TicketIndexContentionError("ticket_index_stale")
        return index.status(signature) | {"rebuilt": False}

    def _rebuild_ticket_index_unlocked(self, index, *, force: bool) -> dict:
        """Rebuild while the caller holds the cross-process index lock."""
        from planfile.core.index_repair import (
            capture_locator_snapshot,
            persist_locator_snapshot,
            reconcile_index,
        )

        max_attempts = 2 if force else 1
        for _attempt in range(max_attempts):
            signature_before = self._ticket_index_signature()
            if not force and index.is_current(signature_before):
                self._reset_ticket_index_rebuild_deferral()
                return index.status(signature_before) | {"rebuilt": False}
            locator_snapshot = capture_locator_snapshot(self, signature_before)
            try:
                count = index.rebuild(self._ticket_index_records(), signature_before)
            except Exception as exc:
                if not isinstance(exc, sqlite3.DatabaseError):
                    raise
                from planfile.core.sqlite_index import _is_sqlite_contention

                if _is_sqlite_contention(exc):
                    self._defer_ticket_index_rebuild()
                    raise TicketIndexContentionError("ticket_index_rebuild_busy") from exc
                index.reset()
                count = index.rebuild(self._ticket_index_records(), signature_before)
            signature_after = self._ticket_index_signature()
            if signature_before != signature_after:
                try:
                    reconciled = reconcile_index(
                        self, index, signature_before, locator_snapshot=locator_snapshot,
                    )
                except sqlite3.OperationalError as exc:
                    from planfile.core.sqlite_index import _is_sqlite_contention

                    if not _is_sqlite_contention(exc):
                        raise
                    reconciled = None
                if reconciled is not None:
                    self._reset_ticket_index_rebuild_deferral()
                    return reconciled
                if force:
                    continue
                self._defer_ticket_index_rebuild()
                raise TicketIndexContentionError(
                    "ticket_index_sources_changed_during_rebuild"
                )
            self._reset_ticket_index_rebuild_deferral()
            if not force and locator_snapshot is not None:
                persist_locator_snapshot(index, signature_after, locator_snapshot)
            return index.status(signature_after) | {
                "rebuilt": True,
                "tickets": count,
            }
        # YAML remains authoritative. Immediate repeated rebuilds during a
        # write burst amplify contention and can exhaust an API worker. Give
        # callers a bounded, exponentially growing window to read durable files.
        self._defer_ticket_index_rebuild()
        raise TicketIndexContentionError(
            "ticket_index_sources_changed_during_rebuild"
        )

    @contextmanager
    def ticket_index_rebuild_lock(self, *, timeout_seconds: float | None = None):
        """Bound contention between readers rebuilding the disposable index."""
        with self._file_lock(
            self._ticket_index_rebuild_lock_path, timeout_seconds=timeout_seconds
        ):
            yield

    def configure_ticket_index(self, enabled: bool, *, before_mutation=None) -> dict:
        """Enable/disable SQLite indexing without deleting its rebuildable data."""
        with self.mutation_lock():
            if before_mutation is not None:
                before_mutation()
            config = self._read_config()
            storage = config.get("storage") or {}
            storage = dict(storage) if isinstance(storage, dict) else {}
            storage["index"] = "sqlite" if enabled else "none"
            config["storage"] = storage
            self._write_config(config)
        if enabled:
            return self.ensure_ticket_index(force=True) | {"enabled": True}
        return self.ticket_index_status()

    def ticket_index_status(self) -> dict:
        index = self._sqlite_ticket_index()
        signature = self._ticket_index_signature() if index.path.exists() else None
        return index.status(signature) | {"enabled": self.ticket_index_enabled()}

    def discover_tickets(
        self, *, mode: str, repository: str | None = None, issue: int | None = None,
        queue: str | None = None, state: str | None = None, limit: int = 50,
        cursor: str | None = None, view: str = "summary",
    ) -> dict:
        """Read an explicit indexed scope; discovery grants no execution claim.

        This query never repairs the index, loads the archive or counts tickets.
        Continuations belong to one normalized query and source generation.
        """
        from planfile.utils.repository import normalize_repository

        from .sqlite_index import RoutingSnapshotUnavailableError

        if type(limit) is not int or not 1 <= limit <= 500 or view not in ("summary", "full"):
            raise ValueError("ticket_discovery_page_invalid")
        repository = normalize_repository(repository)
        if mode == "issue":
            if not repository or type(issue) is not int or issue < 1 or queue is not None or state is not None:
                raise ValueError("ticket_discovery_issue_scope_required")
        elif mode == "queue":
            if issue is not None or not isinstance(queue, str) or not queue.strip() or not isinstance(state, str) or not state.strip():
                raise ValueError("ticket_discovery_queue_scope_required")
        else:
            raise ValueError("ticket_discovery_mode_invalid")
        scope = {"mode": mode, "repository": repository, "issue": issue,
                 "queue": queue, "state": state, "view": view}
        query = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
        continuation = None
        after = (-1, "")
        if cursor is not None:
            try:
                if not isinstance(cursor, str) or not cursor or len(cursor) > 1024:
                    raise ValueError
                continuation = json.loads(base64.b64decode(cursor, altchars=b"-_", validate=True))
                if (not isinstance(continuation, dict)
                        or set(continuation) != {"v", "query", "generation", "after"}
                        or type(continuation["v"]) is not int or continuation["v"] != 1
                        or continuation["query"] != query
                        or not isinstance(continuation["generation"], str)):
                    raise ValueError
                position, ticket_id = continuation["after"]
                if type(position) is not int or position < 0 or not isinstance(ticket_id, str) or not ticket_id:
                    raise ValueError
                after = (position, ticket_id)
            except (ValueError, TypeError, KeyError, binascii.Error):
                raise ValueError("ticket_discovery_cursor_invalid") from None
        if not self.ticket_index_enabled() or not self._ticket_index_path.exists():
            raise TicketIndexContentionError("ticket_index_unavailable")
        signature = self._ticket_index_signature()
        index = self._sqlite_ticket_index()
        generation = hashlib.sha256(index.serialize_signature(signature).encode()).hexdigest()
        try:
            with index._routing_connection(signature):
                pass
            if continuation is not None and continuation["generation"] != generation:
                raise ValueError("ticket_discovery_cursor_expired")
            options = {"limit": limit + 1, "after": after, "summary": view == "summary",
                       "signature": signature}
            rows = (index.lookup_issue(repository, issue, **options) if mode == "issue"
                    else index.queue_page(queue, state, repository=repository, **options))
            if signature != self._ticket_index_signature():
                raise TicketIndexContentionError("ticket_index_changed_during_discovery")
            with index._routing_connection(signature):
                pass
        except RoutingSnapshotUnavailableError as error:
            raise TicketIndexContentionError(str(error)) from error
        next_cursor = None
        if len(rows) > limit:
            last = rows[limit - 1]
            next_cursor = base64.urlsafe_b64encode(json.dumps({
                "v": 1, "query": query, "generation": generation,
                "after": [last["position"], last["id"]],
            }, separators=(",", ":")).encode()).decode()
        return {"schema": "planfile.ticket-discovery/v1", "scope": scope,
                "generation": generation, "tickets": [row["ticket"] for row in rows[:limit]],
                "next_cursor": next_cursor}

    @staticmethod
    def _run_indexed_read(reader):
        from planfile.core.sqlite_index import UnverifiedTicketPayloadError, _is_sqlite_contention

        try:
            return reader()
        except UnverifiedTicketPayloadError as exc:
            raise TicketIndexContentionError("ticket_index_stale") from exc
        except sqlite3.OperationalError as exc:
            if _is_sqlite_contention(exc):
                raise TicketIndexContentionError("ticket_index_sqlite_busy") from exc
            raise

    def indexed_ticket(self, ticket_id: str, *, repair: bool = True) -> Ticket | None:
        (self.ensure_ticket_index if repair else self.require_current_ticket_index)()
        data = self._run_indexed_read(
            lambda: self._sqlite_ticket_index().get_ticket(ticket_id)
        )
        if data is not None:
            if "id" not in data:
                data = dict(data, id=str(ticket_id))
            return self._ticket_from_data(data)
        return None

    def indexed_ticket_summaries(
        self,
        *,
        sprint: str,
        filters: dict,
        offset: int,
        limit: int | None,
        repair: bool = True,
        signature: tuple | None = None,
    ) -> tuple[list[dict], int]:
        if repair:
            self.ensure_ticket_index()
        else:
            self.require_current_ticket_index(signature=signature)
        return self._run_indexed_read(
            lambda: self._sqlite_ticket_index().list_summaries(
                sprint=sprint,
                filters=filters,
                offset=offset,
                limit=limit,
            )
        )

    def indexed_ticket_payloads(
        self,
        *,
        sprint: str,
        filters: dict,
        offset: int,
        limit: int | None,
        repair: bool = True,
        signature: tuple | None = None,
    ) -> tuple[list[dict], int]:
        """Read full ticket JSON directly from the disposable SQLite projection."""
        if repair:
            self.ensure_ticket_index()
        else:
            self.require_current_ticket_index(signature=signature)
        return self._run_indexed_read(
            lambda: self._sqlite_ticket_index().list_payloads(
                sprint=sprint,
                filters=filters,
                offset=offset,
                limit=limit,
            )
        )

    def indexed_ticket_json_response(
        self,
        *,
        sprint: str,
        filters: dict,
        offset: int,
        limit: int | None,
        repair: bool = True,
        signature: tuple | None = None,
    ) -> tuple[bytes, int, int]:
        """Render full ticket JSON from SQLite without a Python object graph."""
        if repair:
            self.ensure_ticket_index()
        else:
            self.require_current_ticket_index(signature=signature)
        return self._run_indexed_read(
            lambda: self._sqlite_ticket_index().render_payloads(
                sprint=sprint,
                filters=filters,
                offset=offset,
                limit=limit,
            )
        )

    def indexed_ticket_json_metrics(
        self,
        *,
        sprint: str,
        filters: dict,
        offset: int,
        limit: int | None,
        repair: bool = True,
        signature: tuple | None = None,
    ) -> tuple[int, int, int]:
        """Measure a full-ticket page before materializing its JSON body."""
        if repair:
            self.ensure_ticket_index()
        else:
            self.require_current_ticket_index(signature=signature)
        return self._run_indexed_read(
            lambda: self._sqlite_ticket_index().payload_page_metrics(
                sprint=sprint,
                filters=filters,
                offset=offset,
                limit=limit,
            )
        )

    def indexed_ticket_operational_response(
        self,
        *,
        sprint: str,
        filters: dict,
        offset: int,
        limit: int | None,
        repair: bool = True,
        signature: tuple | None = None,
    ) -> tuple[bytes, int, int]:
        """Render a bounded operational page without Python JSON object graphs."""
        if repair:
            self.ensure_ticket_index()
        else:
            self.require_current_ticket_index(signature=signature)
        return self._run_indexed_read(
            lambda: self._sqlite_ticket_index().render_operational_payloads(
                sprint=sprint,
                filters=filters,
                offset=offset,
                limit=limit,
            )
        )

    def migrate_legacy_sprint_tasks(
        self,
        sprint: str = "current",
        *,
        acquire_lock: bool = True,
    ) -> dict:
        """Explicitly and safely migrate legacy 'tasks' lists to 'sprint.tickets'.

        Preserves existing ticket IDs, titles (mapped to name), statuses, descriptions,
        and all custom fields. Idempotent: repeated runs will not duplicate or overwrite
        existing tickets. Does not perform destructive deletion of unrelated keys.
        """
        self._sprint_file(sprint)  # validates sprint name
        path = self._sprint_file(sprint)
        if not path.exists():
            return {"sprint": sprint, "migrated": False, "count": 0, "reason": "not_found"}

        from contextlib import nullcontext

        lock_ctx = self.mutation_lock() if acquire_lock else nullcontext()
        with lock_ctx:
            from planfile.core.fastio import read_yaml_fast

            raw = read_yaml_fast(path)
            if not isinstance(raw, dict):
                raise ValueError(f"sprint_document_not_mapping:{sprint}")

            sprint_val = raw.get("sprint")

            has_top_level_tasks = isinstance(raw.get("tasks"), list)
            has_nested_tasks = isinstance(sprint_val, dict) and isinstance(
                sprint_val.get("tasks"), list
            )
            if not has_top_level_tasks and not has_nested_tasks:
                return {
                    "sprint": sprint,
                    "migrated": False,
                    "count": 0,
                    "reason": "no_legacy_tasks",
                }

            legacy_entries: list[tuple[str, int, object]] = []
            if has_top_level_tasks:
                legacy_entries.extend(
                    ("tasks", index, item) for index, item in enumerate(raw["tasks"])
                )
            if has_nested_tasks:
                legacy_entries.extend(
                    ("sprint.tasks", index, item)
                    for index, item in enumerate(sprint_val["tasks"])
                )

            for source, index, item in legacy_entries:
                if not isinstance(item, dict):
                    raise ValueError(
                        f"legacy_task_not_mapping:{source}[{index}]:{type(item).__name__}"
                    )

            if not isinstance(sprint_val, dict):
                sprint_val = {
                    "id": sprint,
                    "name": sprint.replace("-", " ").title(),
                    "status": "active",
                    "tickets": {},
                }
                raw["sprint"] = sprint_val

            tickets_val = sprint_val.get("tickets")
            if not isinstance(tickets_val, dict):
                tickets_val = {}
                sprint_val["tickets"] = tickets_val

            sprint_val.setdefault("id", sprint)
            sprint_val.setdefault("name", sprint.replace("-", " ").title())
            sprint_val.setdefault("status", "active")

            seen_ids: set[str] = set()
            normalized: list[tuple[str, dict]] = []
            generated = 0
            for _source, _index, task in legacy_entries:
                task_data = dict(task)
                ticket_id = str(task_data.get("id") or task_data.get("ticket_id") or "").strip()
                if not ticket_id:
                    while True:
                        generated += 1
                        candidate = f"task_{generated}"
                        if candidate not in tickets_val and candidate not in seen_ids:
                            ticket_id = candidate
                            break
                if ticket_id in seen_ids:
                    raise ValueError(f"duplicate_legacy_task_id:{ticket_id}")
                seen_ids.add(ticket_id)
                task_data["id"] = ticket_id

                if "name" not in task_data and "title" in task_data:
                    task_data["name"] = task_data.pop("title")

                if task_data.get("status") == "cancelled":
                    task_data["status"] = "canceled"

                normalized.append((ticket_id, task_data))

            existing_tickets: dict[str, dict] = {}
            for ticket_id, task_data in normalized:
                if ticket_id not in tickets_val:
                    continue
                existing = tickets_val[ticket_id]
                if not isinstance(existing, dict) or existing != task_data:
                    raise ValueError(
                        f"legacy_task_conflicts_with_existing_ticket:{ticket_id}"
                    )
                existing_tickets[ticket_id] = existing

            migrated_count = 0
            for ticket_id, task_data in normalized:
                if ticket_id in existing_tickets:
                    continue
                tickets_val[ticket_id] = task_data
                migrated_count += 1

            raw.pop("tasks", None)
            if "tasks" in sprint_val:
                sprint_val.pop("tasks", None)

            raw.setdefault("schema", "planfile.sprint/v1")

            self._write_yaml_atomic(path, raw, allow_unicode=True)
            if hasattr(self, "_yaml_cache"):
                self._yaml_cache.pop(str(path), None)

            return {
                "sprint": sprint,
                "migrated": True,
                "count": migrated_count,
                "total_tickets": len(tickets_val),
            }

    def migrate_to_sharded_yaml(
        self,
        *,
        shard_size: int = 100,
        custom_shards: int = 16,
        before_mutation=None,
    ) -> dict:
        """Convert legacy sprint YAML files to the opt-in sharded layout.

        The backend switch happens only after every shard has been read back and
        compared. Legacy files are then moved to a timestamped recovery directory.
        """
        shard_size = max(1, int(shard_size))
        custom_shards = max(1, min(int(custom_shards), 256))
        with self.mutation_lock():
            if before_mutation is not None:
                before_mutation()
            if self._uses_sharded_storage():
                raise ValueError("storage_already_sharded")
            legacy_files = self._all_sprint_files()
            if not legacy_files:
                raise ValueError("storage_has_no_legacy_sprints")

            from planfile.core.fastio import read_yaml_fast
            from planfile.core.sharded_yaml import ShardedYamlStorage

            target_dirs = [
                self._sprints_dir / f"{path.stem}.shards"
                for path in legacy_files
            ]
            occupied = [path for path in target_dirs if path.exists() and any(path.iterdir())]
            if occupied:
                raise ValueError(f"sharded_target_not_empty:{occupied[0]}")

            storage = ShardedYamlStorage(
                self._sprints_dir,
                self._write_yaml_atomic,
                shard_size=shard_size,
                custom_shards=custom_shards,
            )
            created_dirs: list[Path] = []
            migrated_sprints = 0
            migrated_tickets = 0
            try:
                for path in legacy_files:
                    sprint = path.stem
                    snapshot = read_yaml_fast(path) or {}
                    directory = storage.sprint_dir(sprint)
                    if not directory.exists():
                        created_dirs.append(directory)
                    storage.write_sprint(sprint, snapshot)
                    root = snapshot.get("sprint", snapshot) if isinstance(snapshot, dict) else {}
                    expected = root.get("tickets") or {} if isinstance(root, dict) else {}
                    actual = storage.load_sprint(sprint)["sprint"]["tickets"]
                    if expected != actual:
                        raise RuntimeError(f"sharded_migration_verification_failed:{sprint}")
                    migrated_sprints += 1
                    if isinstance(root, dict) and isinstance(root.get("tickets"), (dict, list)):
                        migrated_tickets += len(root.get("tickets"))
                    elif isinstance(snapshot, dict) and isinstance(snapshot.get("tasks"), list):
                        migrated_tickets += len(snapshot.get("tasks"))
            except Exception:
                for directory in created_dirs:
                    if directory.exists():
                        shutil.rmtree(directory)
                raise

            config = self._read_config()
            previous_storage = config.get("storage") or {}
            config["storage"] = {
                "backend": "sharded-yaml",
                "shard_size": shard_size,
                "custom_shards": custom_shards,
                "index": (
                    previous_storage.get("index", "none")
                    if isinstance(previous_storage, dict)
                    else "none"
                ),
            }
            self._write_config(config)

            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
            backup_dir = self.base_dir / "storage-backups" / stamp / "sprints"
            backup_dir.mkdir(parents=True, exist_ok=False)
            moved = []
            for path in legacy_files:
                destination = backup_dir / path.name
                shutil.move(str(path), str(destination))
                moved.append(str(destination))
                mirror = path.with_name(path.name + ".fast.json")
                if mirror.exists():
                    shutil.move(str(mirror), str(backup_dir / mirror.name))

            if hasattr(self, "_yaml_cache"):
                self._yaml_cache.clear()
            if hasattr(self, "_ticket_model_cache"):
                self._ticket_model_cache.clear()
            return {
                "backend": "sharded-yaml",
                "shard_size": shard_size,
                "custom_shards": custom_shards,
                "sprints": migrated_sprints,
                "tickets": migrated_tickets,
                "backup_dir": str(backup_dir),
                "moved_files": moved,
            }

    def create_ticket(self, ticket: Ticket, *, expected_absent: bool = False) -> Ticket:
        """Persist a ticket, optionally requiring an unused ID under the lock."""
        with self.mutation_lock():
            if expected_absent and self._locate_ticket_source(ticket.id) is not None:
                raise ValueError(f"ticket_already_exists: {ticket.id}")
            return self._create_ticket_unlocked(ticket)

    def create_tickets_bulk(self, tickets: list[Ticket]) -> list[Ticket]:
        """Persist validated tickets with one write per affected sprint/shard."""
        if not tickets:
            return []
        with self.mutation_lock():
            return self._create_tickets_bulk_unlocked(tickets)

    def _create_tickets_bulk_unlocked(self, tickets: list[Ticket]) -> list[Ticket]:
        from planfile.core.ticket_radar import BULK_SECONDS

        index_was_current = self._begin_index_mutation()
        radar_deadline = time.monotonic() + BULK_SECONDS
        for ticket in tickets:
            self._prepare_ticket_for_persistence(ticket, radar_deadline=radar_deadline)
        grouped: dict[str, list[Ticket]] = {}
        for ticket in tickets:
            grouped.setdefault(ticket.sprint or "current", []).append(ticket)

        if self._uses_sharded_storage():
            storage = self._sharded_storage()
            for sprint, sprint_tickets in grouped.items():
                storage.upsert_tickets(
                    sprint,
                    {
                        ticket.id: ticket.model_dump(mode="json", exclude_none=True)
                        for ticket in sprint_tickets
                    },
                )
                self._invalidate_sharded_cache(sprint)
        else:
            from planfile.core.fastio import read_yaml_fast

            for sprint, sprint_tickets in grouped.items():
                sprint_file = self._sprint_file(sprint)
                data = read_yaml_fast(sprint_file) or {
                    "sprint": {
                        "id": sprint,
                        "name": sprint.title(),
                        "status": "active",
                        "tickets": {},
                    }
                }
                root = data.get("sprint", data)
                stored = root.setdefault("tickets", {})
                for ticket in sprint_tickets:
                    stored[ticket.id] = ticket.model_dump(mode="json", exclude_none=True)
                data["sprint"] = root
                self._write_yaml_atomic(sprint_file, data, allow_unicode=True)
                if hasattr(self, "_yaml_cache"):
                    self._yaml_cache.pop(str(sprint_file), None)
                from planfile.core.allocator_sprints import update_sprint_highwater_cache
                update_sprint_highwater_cache(sprint_file, sprint_tickets)

        self._append_operational_lines(
            [str(ticket.dsl) for ticket in tickets if ticket.dsl]
        )
        archive_report = (
            self._archive_completed_unlocked()
            if "current" in grouped
            else {"archived": 0}
        )
        self._finish_index_mutation(
            index_was_current,
            upserts=[
                (ticket, ticket.sprint or "current")
                for ticket in tickets
            ],
            moved=archive_report.get("_moved"),
        )
        return tickets

    def list_tickets(self, sprint: str = "current", **filters) -> list[Ticket]:
        """List tickets from the configured physical backend."""
        if not self._uses_sharded_storage():
            return TicketStoreMixin.list_tickets(self, sprint=sprint, **filters)

        storage = self._sharded_storage()
        sprint_ids = storage.sprint_ids() if sprint == "all" else [sprint]
        tickets: list[Ticket] = []
        cache = getattr(self, "_ticket_model_cache", None)
        if cache is None:
            cache = {}
            self._ticket_model_cache = cache
        for sprint_id in sprint_ids:
            signature = storage.signature(sprint_id)
            key = f"sharded:{sprint_id}"
            entry = cache.get(key)
            cached_ids = (ticket.id for ticket in entry[1]) if entry is not None else ()
            evidence_revision = self._ticket_evidence_revision(cached_ids)
            if (
                entry is not None
                and entry[0] == signature
                and entry[2] == evidence_revision
            ):
                tickets.extend(entry[1])
                continue
            snapshot = storage.load_sprint(sprint_id)
            if not isinstance(snapshot, dict):
                continue
            root = snapshot.get("sprint", snapshot)
            if not isinstance(root, dict):
                root = snapshot
            ticket_data = root.get("tickets") if isinstance(root, dict) else {}
            tickets_dict = ticket_data if isinstance(ticket_data, dict) else {}
            ticket_ids = list(tickets_dict.keys())
            if not ticket_ids and isinstance(snapshot.get("tasks"), list):
                ticket_ids = [
                    str(t.get("id") or f"TSK-{i:03d}")
                    for i, t in enumerate(snapshot["tasks"], 1)
                    if isinstance(t, dict)
                ]
            evidence_revision = self._ticket_evidence_revision(ticket_ids)
            models = self._tickets_from_sprint_data(root)
            if not models and "tasks" in snapshot and isinstance(snapshot["tasks"], list):
                models = self._tickets_from_sprint_data(snapshot)
            model_tuple = tuple(models)
            cache[key] = (signature, model_tuple, evidence_revision)
            tickets.extend(model_tuple)
        return self._apply_filters(tickets, **filters)

    def _prepare_ticket_for_persistence(
        self, ticket: Ticket, *, radar_deadline: float | None = None,
    ) -> None:
        from planfile.autonomous_intake import apply_autonomous_intake_on_create
        from planfile.core.operational_dsl import line as operational_line
        from planfile.core.ticket_radar import _enrich_description

        apply_autonomous_intake_on_create(ticket)
        if ticket.contract_version is None:
            ticket.contract_version = TICKET_CONTRACT_VERSION
        if not ticket.dsl:
            _enrich_description(ticket, self.project_dir, deadline=radar_deadline)
            payload = ticket.model_dump(mode="json", exclude_none=True, exclude={"dsl", "history"})
            ticket.dsl = operational_line(
                timestamp=ticket.created_at,
                kind="task",
                source="planfile.ticket",
                ticket_id=ticket.id,
                actor=(ticket.source.tool if ticket.source else None) or (ticket.executor.handler if ticket.executor else None) or "system",
                oql="ticket.create",
                uri=f"planfile://tickets/{ticket.id}/command/create",
                mode="apply",
                status=str(ticket.status.value),
                correlation_id=ticket.id,
                data={"payload": payload},
            )

    def _create_ticket_unlocked(self, ticket: Ticket) -> Ticket:
        """Persist a ticket while the caller holds ``mutation_lock``."""
        index_was_current = self._begin_index_mutation()
        self._prepare_ticket_for_persistence(ticket)
        sprint = ticket.sprint or "current"
        if self._uses_sharded_storage():
            storage = self._sharded_storage()
            storage.upsert_ticket(
                sprint,
                ticket.id,
                ticket.model_dump(mode="json", exclude_none=True),
            )
            self._resolved_sharded_highwater = None
            self._prepared_sharded_allocator_evidence = None
            self._append_operational_line(ticket.dsl)
            self._invalidate_sharded_cache(sprint)
            archive_report = {"archived": 0}
            if sprint == "current":
                archive_report = self._archive_completed_unlocked()
            self._finish_index_mutation(
                index_was_current,
                upserts=[(ticket, sprint)],
                moved=archive_report.get("_moved"),
            )
            return ticket

        sprint_file = self._sprint_file(sprint)

        if sprint_file.exists():
            from planfile.core.fastio import read_yaml_fast

            data = read_yaml_fast(sprint_file) or {}
        else:
            data = {
                "sprint": {"id": sprint, "name": sprint.title(), "status": "active", "tickets": {}}
            }

        sprint_data = data.get("sprint", data)
        if "tickets" not in sprint_data:
            sprint_data["tickets"] = {}

        sprint_data["tickets"][ticket.id] = ticket.model_dump(mode="json", exclude_none=True)
        data["sprint"] = sprint_data

        self._write_yaml_atomic(sprint_file, data, allow_unicode=True)
        self._append_operational_line(ticket.dsl)

        # Invalidate yaml cache
        if hasattr(self, "_yaml_cache"):
            self._yaml_cache.pop(str(sprint_file), None)
        from planfile.core.allocator_sprints import update_sprint_highwater_cache
        update_sprint_highwater_cache(sprint_file, ticket)

        archive_report = (
            self._archive_completed_unlocked()
            if sprint == "current"
            else {"archived": 0}
        )
        self._finish_index_mutation(
            index_was_current,
            upserts=[(ticket, sprint)],
            moved=archive_report.get("_moved"),
        )

        return ticket

    def get_ticket(self, ticket_id: str, *, repair_index: bool = True) -> Ticket | None:
        if self.ticket_index_enabled():
            try:
                return self.indexed_ticket(ticket_id, repair=repair_index)
            except (TicketIndexContentionError, StoreLockTimeoutError):
                # SQLite is only an acceleration layer. Source contention or index
                # rebuild lock timeouts must not make an exact durable-source lookup
                # unavailable.
                pass
        located = self._locate_ticket_source(ticket_id)
        if located is not None:
            raw = located[1]
            if isinstance(raw, dict) and "id" not in raw:
                raw = dict(raw, id=str(ticket_id))
            return self._ticket_from_data(raw)
        return None

    def _ticket_lookup_sprints(self, ticket_id: str):
        """Use current, the durable history locator, then deterministic fallback."""
        checked = {"current"}
        yield "current"
        history_sprint = self._history_locations().get(ticket_id)
        if history_sprint and history_sprint not in checked:
            checked.add(history_sprint)
            yield history_sprint
        for sprint in self._all_sprint_ids():
            if sprint not in checked:
                yield sprint

    def _locate_ticket_source(self, ticket_id: str):
        storage = self._sharded_storage() if self._uses_sharded_storage() else None
        for sprint in self._ticket_lookup_sprints(ticket_id):
            if storage is not None:
                raw = storage.get_ticket(sprint, ticket_id)
            else:
                snapshot = self._read_yaml_cached(self._sprint_file(sprint)) or {}
                root = snapshot.get("sprint", snapshot)
                raw = (root.get("tickets") or {}).get(ticket_id)
            if raw is not None:
                return sprint, raw
        return None

    def _serialize_update_value(self, value):
        """Convert rich Python/Pydantic values into YAML-safe primitives."""
        if isinstance(value, BaseModel):
            return value.model_dump(mode="json", exclude_none=True)
        if isinstance(value, Enum):
            return value.value
        if isinstance(value, list):
            return [self._serialize_update_value(item) for item in value]
        if isinstance(value, dict):
            return {key: self._serialize_update_value(item) for key, item in value.items()}
        return value

    @staticmethod
    def _execution_state(ticket_data: dict) -> str | None:
        execution = ticket_data.get("execution")
        if not isinstance(execution, dict):
            return None
        return execution.get("state")

    @staticmethod
    def _detach_history_dsl(entry: dict) -> str:
        """Move the replayable line to the operational journal only.

        The same line is appended to ``events/operations.jsonl``. Keeping a
        second copy in every history entry makes sprint rewrites and snapshots
        grow with duplicated payload while history still has all audit fields
        needed for display and triage.
        """
        return str(entry.pop("dsl", "") or "")

    @classmethod
    def _build_history_entry(
        cls,
        previous: dict,
        current: dict,
        changed_keys: list[str],
        reason: str | None = None,
        actor: str | None = None,
    ) -> dict:
        previous_status = previous.get("status")
        current_status = current.get("status")
        previous_state = cls._execution_state(previous)
        current_state = cls._execution_state(current)
        entry = {
            "timestamp": current["updated_at"],
            "action": "update",
            "source": "planfile.store",
            "changes": changed_keys,
        }
        if previous_status != current_status:
            entry["action"] = "status_change"
            entry["status"] = current_status
            entry["previous_status"] = previous_status
        if previous_state != current_state:
            entry["execution_state"] = current_state
            entry["previous_execution_state"] = previous_state
        if reason:
            entry["reason"] = reason
        if actor:
            entry["actor"] = actor
            entry["by"] = actor  # alias for "by whom"
        from planfile.core.operational_dsl import line as operational_line

        ticket_id = str(current.get("id") or previous.get("id") or "-")
        entry["dsl"] = operational_line(
            timestamp=entry["timestamp"],
            kind="task",
            source="planfile.history",
            ticket_id=ticket_id,
            actor=actor or "system",
            oql=f"ticket.{entry['action']}",
            uri=f"planfile://tickets/{ticket_id}/command/{entry['action']}",
            mode="apply",
            status=str(current_status or current_state or "recorded"),
            correlation_id=ticket_id,
            data={"payload": {
                "changes": changed_keys,
                "reason": reason or "",
                "previous_status": previous_status,
                "status": current_status,
                "previous_execution_state": previous_state,
                "execution_state": current_state,
            }},
        )
        return entry

    def update_ticket(
        self,
        ticket_id: str,
        reason: str | None = None,
        actor: str | None = None,
        expected_updated_at: str | None = None,
        expected_snapshot: dict | None = None,
        **updates,
    ) -> Ticket | None:
        """Update a ticket. If status (or execution state) changes, a structured history entry
        is appended automatically, including optional `reason` (why) and `actor` (who / by whom).
        Use reason/actor (or _reason/_actor in **updates) for rich audit on status transitions.
        """
        if "_priority_receipt" in updates:
            raise ValueError("priority_write_receipts_are_store_managed")
        with self.mutation_lock():
            ticket = self._update_ticket_unlocked(
                ticket_id,
                reason=reason,
                actor=actor,
                expected_updated_at=expected_updated_at,
                expected_snapshot=expected_snapshot,
                _proposal_rebind=False,
                **updates,
            )
            if ticket is not None and ticket.status == "done":
                from planfile.sync.completion import enqueue_completion

                try:
                    enqueue_completion(self, ticket)
                except Exception:
                    import warnings

                    # The local mutation already committed. Never report it as
                    # failed or claim remote completion; the worker reconciles
                    # this durable done record after enqueue failure/restart.
                    warnings.warn(
                        "sync_completion_enqueue_failed: local ticket committed; "
                        "remote completion unverified; retry worker will reconcile",
                        RuntimeWarning, stacklevel=2,
                    )
            return ticket

    @staticmethod
    def _updated_at_instant(value: object) -> datetime | None:
        if isinstance(value, datetime):
            parsed = value
        elif isinstance(value, str) and value:
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                return None
        else:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    def _guard_expected_updated_at(
        self,
        previous: dict | Ticket,
        expected_updated_at: str | None,
    ) -> datetime | None:
        """Check the precondition and return the effective time under the same lock."""
        # get_ticket() has already projected the journal into the Ticket model.
        actual_updated_at = (
            previous.updated_at if isinstance(previous, Ticket)
            else self._project_ticket_evidence(previous).get("updated_at")
        )
        actual_instant = self._updated_at_instant(actual_updated_at)
        if expected_updated_at is None:
            return actual_instant
        expected_instant = self._updated_at_instant(expected_updated_at)
        if (
            actual_instant is not None
            and expected_instant is not None
            and actual_instant == expected_instant
        ):
            return actual_instant
        if str(actual_updated_at or "") == str(expected_updated_at):
            return actual_instant
        raise TicketUpdatedAtConflictError("ticket_updated_at_precondition_failed")

    def _next_updated_at(
        self, ticket_id: str, previous: dict | Ticket, expected_updated_at: str | None = None
    ) -> str:
        """Retire the current CAS token even if the wall clock stalls or steps back."""
        # Older sprint mappings may only have an ID on the outer key. Supply
        # it for the journal lookup without changing the raw snapshot.
        if isinstance(previous, dict) and "id" not in previous:
            previous = {**previous, "id": ticket_id}
        prior = self._guard_expected_updated_at(previous, expected_updated_at)
        now = datetime.now(timezone.utc)
        if prior is not None and now <= prior:
            now = prior + timedelta(microseconds=1)
        return now.isoformat()

    def reprioritize_with_receipt(
        self,
        ticket_id: str,
        priority: str,
        *,
        request_id: str,
        expected_updated_at: str,
        actor: str,
        reason: str,
        validate: Callable[[Ticket], None] | None = None,
    ) -> tuple[Ticket, PriorityWriteReceipt, bool] | None:
        """Apply and record a keyed priority change under the existing writer lock."""
        from planfile.sync.priority import normalize_inbound_priority

        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9._:/-]{1,128}", request_id):
            raise ValueError("invalid_priority_request_id")
        if not isinstance(actor, str) or not actor.strip() or not isinstance(reason, str) or not reason.strip():
            raise ValueError("priority_write_actor_and_reason_required")
        expected = self._updated_at_instant(expected_updated_at)
        if expected is None:
            raise TicketUpdatedAtConflictError("ticket_updated_at_precondition_failed")
        priority = normalize_inbound_priority({"id": ticket_id, "priority": priority})

        def digest(parts: list[str]) -> str:
            return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()

        key = digest([actor, request_id])
        request = digest([priority, expected.isoformat(), reason])
        with self.mutation_lock():
            current = self.get_ticket(ticket_id, repair_index=False)
            if current is None:
                return None
            for record in current.priority_write_receipts or []:
                if record.key_digest == key:
                    if record.request_digest != request:
                        raise PriorityWriteRequestConflictError("request_id_reused")
                    return current, record, True
            if validate is not None:
                validate(current)
            updated = self._update_ticket_unlocked(
                ticket_id,
                priority=priority,
                expected_updated_at=expected_updated_at,
                actor=actor,
                reason=reason,
                _priority_receipt=(key, request),
            )
            if updated is None or not updated.priority_write_receipts:
                raise RuntimeError("priority_write_receipt_missing")
            return updated, updated.priority_write_receipts[-1], False

    @staticmethod
    def _add_priority_write_receipt(
        row: dict, request: tuple[str, str] | None
    ) -> None:
        if request is None:
            return
        key, fingerprint = request
        record = {
            "key_digest": key,
            "request_digest": fingerprint,
            "native_revision": row["updated_at"],
        }
        receipts = row.get("priority_write_receipts") or []
        row["priority_write_receipts"] = [*receipts, record][-50:]

    def _guard_immutable_terminal_reopen(
        self,
        previous: dict,
        serialized_updates: dict,
    ) -> None:
        """Keep ordinary updates monotonic after done/canceled.

        Terminal-to-terminal corrections remain possible, and append-only
        evidence uses its dedicated API. What is forbidden is projecting an
        active status or execution state onto work that was already completed
        or canceled.
        """

        previous_status = str(previous.get("status") or "")
        if previous_status not in self.IMMUTABLE_TERMINAL_STATUSES:
            return

        requested_status = str(serialized_updates.get("status") or previous_status)
        if requested_status not in self.TERMINAL_STATUSES:
            raise ImmutableTerminalReopenError("immutable_terminal_reopen")

        execution_update = serialized_updates.get("execution")
        if not isinstance(execution_update, dict) or "state" not in execution_update:
            return
        requested_state = str(execution_update.get("state") or "")
        if requested_state != requested_status:
            raise ImmutableTerminalReopenError("immutable_terminal_reopen")

    def _require_evidence_target(self, ticket: Ticket, expected: Mapping[str, str]) -> None:
        from planfile.core.claim_receipts import (
            authoritative_repository,
            authoritative_store_identity,
        )

        allowed = {"store_identity", "name", "repository"}
        if (
            not {"store_identity", "name"} <= set(expected) <= allowed
            or not all(isinstance(value, str) and value.strip() for value in expected.values())
        ):
            raise ValueError("evidence_expected_target_invalid")
        if expected["store_identity"] != authoritative_store_identity(self):
            raise EvidenceTargetMismatchError("evidence_target_store_mismatch")
        if expected["name"] != ticket.name:
            raise EvidenceTargetMismatchError("evidence_target_name_mismatch")
        if "repository" in expected:
            from planfile.utils.repository import normalize_repository

            if normalize_repository(expected["repository"]) != authoritative_repository(self, ticket):
                raise EvidenceTargetMismatchError("evidence_target_repository_mismatch")

    def append_ticket_evidence(
        self,
        ticket_id: str,
        *,
        idempotency_key: str,
        collection: str,
        evidence: dict,
        notes: list[str] | None = None,
        artifacts: list[str] | None = None,
        reason: str,
        actor: str,
        expected_updated_at: str | None = None,
        expected_target: Mapping[str, str] | None = None,
    ) -> tuple[Ticket | None, bool]:
        """Append evidence without a client-side read/modify/write race.

        Returns ``(ticket, recorded)``. Under one lock, an identical replay
        returns the current ticket with ``recorded=False``, a conflicting key or
        payload raises ValueError, and only a new receipt checks ``expected_updated_at``.
        A stale revision raises TicketUpdatedAtConflictError before any append.

        Two stores can use the same ticket ID. A writer that learned the ID elsewhere
        passes ``expected_target`` with the observed ``store_identity`` and ticket
        ``name``, and optionally the ``repository``. Another target raises
        EvidenceTargetMismatchError, also for a replay, before anything is written.
        """

        key = str(idempotency_key or "").strip()
        if not key:
            raise ValueError("evidence_idempotency_key_required")
        if len(key) > 240:
            raise ValueError("evidence_idempotency_key_too_long")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", str(collection or "")):
            raise ValueError("evidence_collection_invalid")
        if not isinstance(evidence, dict) or not evidence:
            raise ValueError("evidence_payload_required")
        if not str(actor or "").strip():
            raise ValueError("evidence_actor_required")
        if not str(reason or "").strip():
            raise ValueError("evidence_reason_required")

        from planfile.core.models.ticket import (
            CRITERION_ACCEPTANCE_COLLECTION,
            RUN_EVENT_COLLECTION,
            CriterionAcceptanceRecord,
            TicketRunEvent,
        )

        if collection == CRITERION_ACCEPTANCE_COLLECTION and (
            not isinstance(expected_updated_at, str) or not expected_updated_at.strip()
        ):
            raise ValueError("criterion_acceptance_expected_updated_at_required")

        with self.mutation_lock():
            index_was_current = self._begin_index_mutation()
            # Do not wait for a disposable-index rebuild while holding the
            # authoritative writer lock. A stale index has a durable-source
            # fallback; evidence serialization and replay still use this lock.
            current = self.get_ticket(ticket_id, repair_index=False)
            if current is None:
                return None, False
            if expected_target is not None:
                self._require_evidence_target(current, expected_target)

            run_event = collection == RUN_EVENT_COLLECTION
            if run_event:
                observation = TicketRunEvent.model_validate(evidence)
                if key != observation.event_id or actor != observation.actor or notes or artifacts:
                    raise ValueError("execution_event_evidence_mismatch")
                evidence = observation.model_dump(mode="json", exclude_none=True)
                existing = [
                    item.model_dump(mode="json", exclude_none=True)
                    for item in current.execution_events or []
                ]
            else:
                if collection == CRITERION_ACCEPTANCE_COLLECTION:
                    record = CriterionAcceptanceRecord.model_validate(evidence)
                    if key != record.nonce:
                        raise ValueError("criterion_acceptance_idempotency_nonce_mismatch")
                    criteria_digests = {
                        hashlib.sha256(item.encode("utf-8")).hexdigest()
                        for item in (current.acceptance_criteria or [])
                        if isinstance(item, str) and item.strip()
                    }
                    if record.criterion_sha256 not in criteria_digests:
                        raise ValueError("criterion_acceptance_text_not_found_in_ticket")
                    from planfile.acceptance_mapping import (
                        _canonical_sha256,
                        _resolve_ticket_scope,
                    )

                    ticket_scope = _resolve_ticket_scope(current.model_dump(mode="json"))
                    if ticket_scope is not None and record.scope != ticket_scope:
                        raise ValueError("criterion_acceptance_scope_mismatch")
                    expected_receipt = {
                        "isolated_projection_only": True,
                        "ticket_id": ticket_id,
                        "criterion_id": record.criterion_id,
                        "criterion_version": record.criterion_version,
                        "criterion_sha256": record.criterion_sha256,
                        "evidence_sha256": record.evidence_sha256,
                        "merge_commit": record.merge_commit,
                        "attestation_id": record.attestation_id,
                        "decision_ref": record.decision_ref,
                        "reviewer_actor": record.reviewer_actor,
                        "scope": record.scope,
                        "decided_at": record.decided_at,
                    }
                    if record.receipt_digest != _canonical_sha256(expected_receipt):
                        raise ValueError("criterion_acceptance_receipt_digest_mismatch")
                    evidence = record.model_dump(mode="json", exclude_none=True)
                result = current.outputs.result if current.outputs else None
                if result is None:
                    result = {}
                if not isinstance(result, dict):
                    raise ValueError("ticket_output_result_not_object")
                existing = result.get(collection) or []
            if not isinstance(existing, list):
                raise ValueError("evidence_collection_not_list")

            serialized_evidence = self._serialize_update_value(evidence)
            if not run_event and serialized_evidence.setdefault("idempotency_key", key) != key:
                raise ValueError("evidence_idempotency_conflict")
            for item in existing:
                existing_key = item.get("event_id") if run_event else self._evidence_item_key(item)
                if existing_key != key:
                    continue
                normalized_existing = self._serialize_update_value(item)
                if not run_event:
                    normalized_existing.setdefault("idempotency_key", key)
                if normalized_existing != serialized_evidence:
                    raise ValueError("evidence_idempotency_conflict")
                return current, False

            if run_event:
                # Execution observations never advance the ticket revision.
                self._guard_expected_updated_at(current, expected_updated_at)
                timestamp = datetime.now(timezone.utc).isoformat()
            else:
                timestamp = self._next_updated_at(ticket_id, current, expected_updated_at)
            event = {
                "schema": "planfile.ticket-evidence-event/v1",
                "timestamp": timestamp,
                "ticket_id": ticket_id,
                "idempotency_key": key,
                "collection": collection,
                "evidence": serialized_evidence,
                "notes": list(dict.fromkeys(str(item) for item in notes or [] if str(item))),
                "artifacts": list(dict.fromkeys(str(item) for item in artifacts or [] if str(item))),
                "actor": str(actor),
                "reason": str(reason),
            }
            self._append_ticket_evidence_event(ticket_id, event)
            from planfile.core.operational_dsl import line as operational_line

            self._append_operational_line(
                operational_line(
                    timestamp=timestamp,
                    kind="evidence",
                    source="planfile.evidence",
                    ticket_id=ticket_id,
                    actor=str(actor),
                    oql="ticket.evidence.append",
                    uri=f"planfile://tickets/{ticket_id}/evidence/{collection}/append",
                    mode="apply",
                    status="recorded",
                    correlation_id=ticket_id,
                    receipt_ref=f"evidence://{ticket_id}/{key}",
                    replayable=False,
                    data={
                        "payload": {
                            "collection": collection,
                            "idempotency_key": key,
                            "reason": str(reason),
                            "evidence_keys": sorted(serialized_evidence),
                        }
                    },
                )
            )
            projected = self._apply_ticket_evidence_events(
                current.model_dump(mode="json", exclude_none=True),
                [event],
            )
            model = self._ticket_from_data(projected)
            if model is not None:
                self._finish_index_mutation(
                    index_was_current,
                    upserts=[(model, model.sprint or "current")],
                )
            return model, True

    def _apply_autonomous_intake_update(
        self,
        previous: dict,
        candidate: dict,
        serialized_updates: dict,
    ) -> None:
        from planfile.autonomous_intake import (
            ensure_autonomous_admission,
            reconcile_autonomous_intake_update,
            requests_execution,
        )

        # Reconciliation rewrites execution.state, so read the request first.
        entering_execution = requests_execution(previous, serialized_updates)
        reconcile_autonomous_intake_update(previous, candidate, serialized_updates)
        if entering_execution:
            ensure_autonomous_admission(candidate)

    def _validate_ticket_update(
        self,
        previous: dict,
        candidate: dict,
        updated_keys: set[str],
    ) -> Ticket | None:
        """Validate a mutated ticket payload before persisting it to storage."""
        try:
            return self._validate_ticket_data(candidate)
        except Exception as exc:
            if self._ticket_from_data(previous) is not None:
                raise ValueError(f"invalid_ticket_update: {exc}") from exc
            errors_fn = getattr(exc, "errors", None)
            if callable(errors_fn):
                for err in errors_fn():
                    loc = err.get("loc") if isinstance(err, dict) else None
                    if loc and str(loc[0]) in updated_keys:
                        raise ValueError(f"invalid_ticket_update: {exc}") from exc
            return None

    def _update_ticket_unlocked(
        self,
        ticket_id: str,
        reason: str | None = None,
        actor: str | None = None,
        expected_updated_at: str | None = None,
        expected_snapshot: dict | None = None,
        _proposal_rebind: bool = False,
        _priority_receipt: tuple[str, str] | None = None,
        **updates,
    ) -> Ticket | None:
        # A reviewed provenance correction has no ticket-lifecycle effects.
        if _proposal_rebind and (
            set(updates) != {"source"} or expected_snapshot is None or not expected_updated_at
        ):
            raise ValueError("invalid_proposal_rebind")
        if "priority_write_receipts" in updates:
            raise ValueError("priority_write_receipts_are_store_managed")
        index_was_current = self._begin_index_mutation()
        if self._uses_sharded_storage():
            return self._update_ticket_sharded_unlocked(
                ticket_id,
                reason=reason,
                actor=actor,
                expected_updated_at=expected_updated_at,
                expected_snapshot=expected_snapshot,
                _index_was_current=index_was_current,
                _proposal_rebind=_proposal_rebind,
                _priority_receipt=_priority_receipt,
                **updates,
            )

        from planfile.core.fastio import read_yaml_fast

        for sprint in self._ticket_lookup_sprints(ticket_id):
            sprint_file = self._sprint_file(sprint)
            data = read_yaml_fast(sprint_file) or {}
            sprint_data = data.get("sprint", data)
            tickets = sprint_data.get("tickets", {})
            if ticket_id in tickets:
                previous = dict(tickets[ticket_id])
                if expected_snapshot is not None and previous != expected_snapshot:
                    raise ValueError(f"stale_ticket_snapshot: {ticket_id}")
                updated_at = self._next_updated_at(ticket_id, previous, expected_updated_at)
                # Extract history metadata (reason=why the change, actor/by=who performed it)
                # Support both named params (from high-level methods) and _-prefixed or bare in updates
                history_reason = (
                    reason or updates.pop("reason", None) or updates.pop("_reason", None)
                )
                history_actor = actor or updates.pop("actor", None) or updates.pop("_actor", None)

                serialized_updates = {
                    key: self._serialize_update_value(value) for key, value in updates.items()
                }
                self._guard_immutable_terminal_reopen(previous, serialized_updates)
                terminal_status = serialized_updates.get("status")
                if terminal_status in {"done", "canceled", "blocked", "failed"}:
                    execution_update = serialized_updates.get("execution")
                    if not isinstance(execution_update, dict):
                        execution_update = dict(previous.get("execution") or {})
                    else:
                        execution_update = dict(execution_update)
                    execution_update["state"] = terminal_status
                    execution_update["assigned_to"] = None
                    execution_update["lease_expires_at"] = None
                    execution_update["finished_at"] = datetime.now(timezone.utc).isoformat()
                    serialized_updates["execution"] = execution_update
                candidate = dict(previous)
                candidate.update(serialized_updates)
                self._apply_autonomous_intake_update(previous, candidate, serialized_updates)
                candidate["updated_at"] = updated_at
                self._add_priority_write_receipt(candidate, _priority_receipt)
                changed_keys = sorted(
                    key
                    for key, value in serialized_updates.items()
                    if key != "history" and previous.get(key) != value
                )
                operational_dsl = ""
                if changed_keys and "history" not in serialized_updates:
                    history = list(candidate.get("history") or [])
                    entry = self._build_history_entry(
                        previous,
                        candidate,
                        changed_keys,
                        reason=history_reason,
                        actor=history_actor,
                    )
                    operational_dsl = self._detach_history_dsl(entry)
                    history.append(entry)
                    candidate["history"] = history if _proposal_rebind else history[-200:]
                model = self._validate_ticket_update(previous, candidate, set(serialized_updates))
                tickets[ticket_id] = candidate
                self._write_yaml_atomic(sprint_file, data, allow_unicode=True)
                if changed_keys and "history" not in serialized_updates:
                    self._append_operational_line(operational_dsl)
                if hasattr(self, "_yaml_cache"):
                    self._yaml_cache.pop(str(sprint_file), None)
                archive_report = (
                    self._archive_completed_unlocked()
                    if not _proposal_rebind and sprint_file == self._sprint_file("current")
                    else {"archived": 0}
                )
                if model is not None:
                    self._finish_index_mutation(
                        index_was_current,
                        upserts=[(model, sprint_file.stem)],
                        moved=archive_report.get("_moved"),
                    )
                return model
        return None

    def _update_ticket_sharded_unlocked(
        self,
        ticket_id: str,
        reason: str | None = None,
        actor: str | None = None,
        expected_updated_at: str | None = None,
        expected_snapshot: dict | None = None,
        _index_was_current: bool = False,
        _proposal_rebind: bool = False,
        _priority_receipt: tuple[str, str] | None = None,
        **updates,
    ) -> Ticket | None:
        storage = self._sharded_storage()
        located = self._locate_ticket_source(ticket_id)
        if located is None:
            return None
        sprint, ticket_data = located
        previous = dict(ticket_data)
        if expected_snapshot is not None and previous != expected_snapshot:
            raise ValueError(f"stale_ticket_snapshot: {ticket_id}")
        updated_at = self._next_updated_at(ticket_id, previous, expected_updated_at)
        history_reason = reason or updates.pop("reason", None) or updates.pop("_reason", None)
        history_actor = actor or updates.pop("actor", None) or updates.pop("_actor", None)
        serialized_updates = {
            key: self._serialize_update_value(value) for key, value in updates.items()
        }
        self._guard_immutable_terminal_reopen(previous, serialized_updates)
        terminal_status = serialized_updates.get("status")
        if terminal_status in {"done", "canceled", "blocked", "failed"}:
            execution_update = serialized_updates.get("execution")
            if not isinstance(execution_update, dict):
                execution_update = dict(previous.get("execution") or {})
            else:
                execution_update = dict(execution_update)
            execution_update["state"] = terminal_status
            execution_update["assigned_to"] = None
            execution_update["lease_expires_at"] = None
            execution_update["finished_at"] = datetime.now(timezone.utc).isoformat()
            serialized_updates["execution"] = execution_update

        current = dict(previous)
        current.update(serialized_updates)
        self._apply_autonomous_intake_update(previous, current, serialized_updates)
        current["updated_at"] = updated_at
        self._add_priority_write_receipt(current, _priority_receipt)
        changed_keys = sorted(
            key
            for key, value in serialized_updates.items()
            if key != "history" and previous.get(key) != value
        )
        operational_dsl = ""
        if changed_keys and "history" not in serialized_updates:
            history = list(current.get("history") or [])
            entry = self._build_history_entry(
                previous,
                current,
                changed_keys,
                reason=history_reason,
                actor=history_actor,
            )
            operational_dsl = self._detach_history_dsl(entry)
            history.append(entry)
            current["history"] = history if _proposal_rebind else history[-200:]

        model = self._validate_ticket_update(previous, current, set(serialized_updates))
        storage.upsert_ticket(sprint, ticket_id, current)
        if changed_keys and "history" not in serialized_updates:
            self._append_operational_line(operational_dsl)
        self._invalidate_sharded_cache(sprint)
        archive_report = (
            self._archive_completed_unlocked() if not _proposal_rebind and sprint == "current" else {"archived": 0}
        )
        if model is not None:
            self._finish_index_mutation(
                _index_was_current,
                upserts=[(model, sprint)],
                moved=archive_report.get("_moved"),
            )
        return model

    def delete_ticket(self, ticket_id: str) -> bool:
        """Delete a ticket by ID. Returns True if deleted, False if not found."""
        if self._uses_sharded_storage():
            with self.mutation_lock():
                index_was_current = self._begin_index_mutation()
                storage = self._sharded_storage()
                located = storage.locate_ticket(ticket_id)
                if located is None:
                    return False
                sprint, deleted_ticket = located
                storage.delete_ticket(sprint, ticket_id)
                from planfile.core.operational_dsl import line as operational_line

                self._append_operational_line(operational_line(
                    kind="task", source="planfile.store", ticket_id=ticket_id,
                    actor="planfile.store", oql="ticket.delete",
                    uri=f"planfile://tickets/{ticket_id}/command/delete", mode="apply",
                    status="deleted", replayable=False, correlation_id=ticket_id,
                    data={"payload": {
                        "name": deleted_ticket.get("name"),
                        "status": deleted_ticket.get("status"),
                    }},
                ))
                self._invalidate_sharded_cache(sprint)
                self._finish_index_mutation(
                    index_was_current,
                    deletes=[ticket_id],
                )
                return True

        from planfile.core.fastio import read_yaml_fast

        with self.mutation_lock():
            index_was_current = self._begin_index_mutation()
            for sprint_file in self._all_sprint_files():
                data = read_yaml_fast(sprint_file) or {}
                sprint_data = data.get("sprint", data)
                tickets = sprint_data.get("tickets", {})
                if ticket_id in tickets:
                    from planfile.core.operational_dsl import line as operational_line

                    deleted_ticket = dict(tickets[ticket_id])
                    del tickets[ticket_id]
                    self._write_yaml_atomic(sprint_file, data, allow_unicode=True)
                    self._append_operational_line(operational_line(
                        kind="task", source="planfile.store", ticket_id=ticket_id,
                        actor="planfile.store", oql="ticket.delete",
                        uri=f"planfile://tickets/{ticket_id}/command/delete", mode="apply",
                        status="deleted", replayable=False, correlation_id=ticket_id,
                        data={"payload": {"name": deleted_ticket.get("name"), "status": deleted_ticket.get("status")}},
                    ))
                    if hasattr(self, "_yaml_cache"):
                        self._yaml_cache.pop(str(sprint_file), None)
                    self._finish_index_mutation(
                        index_was_current,
                        deletes=[ticket_id],
                    )
                    return True
        return False

    def move_ticket(self, ticket_id: str, to_sprint: str) -> bool:
        """Move a ticket and its history locator under one lock, with rollback."""
        self._sprint_file(to_sprint)  # validate
        if self._uses_sharded_storage():
            with self.mutation_lock():
                index_was_current = self._begin_index_mutation()
                storage = self._sharded_storage()
                located = storage.locate_ticket(ticket_id)
                if located is None:
                    return False
                source_sprint, previous_ticket = located
                if source_sprint == to_sprint:
                    return True
                if storage.get_ticket(to_sprint, ticket_id) is not None:
                    raise ValueError(f"ticket_exists_in_target_sprint:{ticket_id}:{to_sprint}")

                moved_ticket = dict(previous_ticket)
                moved_ticket["sprint"] = to_sprint
                moved_ticket["updated_at"] = self._next_updated_at(ticket_id, previous_ticket)
                history = list(moved_ticket.get("history") or [])
                entry = self._build_history_entry(
                    previous_ticket,
                    moved_ticket,
                    ["sprint"],
                    reason="move_ticket",
                )
                operational_dsl = self._detach_history_dsl(entry)
                history.append(entry)
                moved_ticket["history"] = history[-200:]

                try:
                    storage.upsert_ticket(to_sprint, ticket_id, moved_ticket)
                    removed = storage.delete_ticket(source_sprint, ticket_id)
                    if removed is None:
                        raise RuntimeError(f"ticket_disappeared_during_move:{ticket_id}")
                    self._move_history_location_unlocked(ticket_id, to_sprint)
                except Exception:
                    # Keep the destination copy if restoring the source also fails.
                    storage.upsert_ticket(source_sprint, ticket_id, previous_ticket)
                    storage.delete_ticket(to_sprint, ticket_id)
                    raise
                finally:
                    self._invalidate_sharded_cache(source_sprint)
                    self._invalidate_sharded_cache(to_sprint)
                self._append_operational_line(operational_dsl)
                model = self._ticket_from_data(moved_ticket)
                if model is not None:
                    self._finish_index_mutation(
                        index_was_current,
                        upserts=[(model, to_sprint)],
                    )
                return True

        from planfile.core.fastio import mirror_path, read_yaml_fast

        destination_file = self._sprint_file(to_sprint)
        with self.mutation_lock():
            index_was_current = self._begin_index_mutation()
            for source_file in self._all_sprint_files():
                source_data = read_yaml_fast(source_file) or {}
                if not isinstance(source_data, dict):
                    continue
                source_root = source_data.get("sprint", source_data)
                if not isinstance(source_root, dict):
                    source_root = source_data
                source_tickets = source_root.get("tickets", {})
                if not isinstance(source_tickets, dict) or ticket_id not in source_tickets:
                    continue
                if source_file == destination_file:
                    return True

                source_before = deepcopy(source_data)
                previous_ticket = dict(source_tickets[ticket_id])
                moved_ticket = dict(previous_ticket)
                moved_ticket["sprint"] = to_sprint
                moved_ticket["updated_at"] = self._next_updated_at(ticket_id, previous_ticket)
                history = list(moved_ticket.get("history") or [])
                entry = self._build_history_entry(
                    previous_ticket,
                    moved_ticket,
                    ["sprint"],
                    reason="move_ticket",
                )
                operational_dsl = self._detach_history_dsl(entry)
                history.append(entry)
                moved_ticket["history"] = history[-200:]

                destination_existed = destination_file.exists()
                destination_before = read_yaml_fast(destination_file) if destination_existed else None
                destination_data = deepcopy(destination_before) or {
                    "sprint": {
                        "id": to_sprint,
                        "name": to_sprint.replace("-", " ").title(),
                        "status": "active",
                        "tickets": {},
                    }
                }
                destination_root = destination_data.get("sprint", destination_data)
                destination_tickets = destination_root.setdefault("tickets", {})
                if ticket_id in destination_tickets:
                    raise ValueError(f"ticket_exists_in_target_sprint:{ticket_id}:{to_sprint}")
                destination_tickets[ticket_id] = moved_ticket
                destination_data["sprint"] = destination_root

                try:
                    self._write_yaml_atomic(destination_file, destination_data, allow_unicode=True)
                    del source_tickets[ticket_id]
                    self._write_yaml_atomic(source_file, source_data, allow_unicode=True)
                    self._move_history_location_unlocked(ticket_id, to_sprint)
                except Exception:
                    # Never discard the destination until the source is durable again.
                    self._write_yaml_atomic(source_file, source_before, allow_unicode=True)
                    if destination_existed and destination_before is not None:
                        self._write_yaml_atomic(destination_file, destination_before, allow_unicode=True)
                    else:
                        destination_file.unlink(missing_ok=True)
                        mirror_path(destination_file).unlink(missing_ok=True)
                    raise
                finally:
                    if hasattr(self, "_yaml_cache"):
                        self._yaml_cache.pop(str(source_file), None)
                        self._yaml_cache.pop(str(destination_file), None)
                self._append_operational_line(operational_dsl)
                model = self._ticket_from_data(moved_ticket)
                if model is not None:
                    self._finish_index_mutation(
                        index_was_current,
                        upserts=[(model, to_sprint)],
                    )
                return True
        return False

    def delete_tickets_bulk(self, ticket_ids: list[str]) -> tuple[list[str], list[str]]:
        """Delete multiple tickets by ID. Returns (deleted_ids, not_found_ids)."""
        if self._uses_sharded_storage():
            deleted: list[str] = []
            not_found: list[str] = []
            deleted_tickets: dict[str, dict] = {}
            changed_sprints: set[str] = set()
            with self.mutation_lock():
                index_was_current = self._begin_index_mutation()
                storage = self._sharded_storage()
                for ticket_id in ticket_ids:
                    located = storage.locate_ticket(ticket_id)
                    if located is None:
                        not_found.append(ticket_id)
                        continue
                    sprint, ticket = located
                    removed = storage.delete_ticket(sprint, ticket_id)
                    if removed is None:
                        not_found.append(ticket_id)
                        continue
                    deleted.append(ticket_id)
                    deleted_tickets[ticket_id] = ticket
                    changed_sprints.add(sprint)
                from planfile.core.operational_dsl import line as operational_line

                for ticket_id in deleted:
                    deleted_ticket = deleted_tickets[ticket_id]
                    self._append_operational_line(operational_line(
                        kind="task", source="planfile.store", ticket_id=ticket_id,
                        actor="planfile.store", oql="ticket.delete",
                        uri=f"planfile://tickets/{ticket_id}/command/delete", mode="apply",
                        status="deleted", replayable=False, correlation_id=ticket_id,
                        data={"payload": {
                            "name": deleted_ticket.get("name"),
                            "status": deleted_ticket.get("status"),
                        }},
                    ))
                for sprint in changed_sprints:
                    self._invalidate_sharded_cache(sprint)
                self._finish_index_mutation(
                    index_was_current,
                    deletes=deleted,
                )
            return deleted, not_found

        deleted = []
        not_found = []

        with self.mutation_lock():
            index_was_current = self._begin_index_mutation()
            # Load all sprint files into memory
            from planfile.core.fastio import read_yaml_fast

            sprint_contents = {}
            for sprint_file in self._all_sprint_files():
                sprint_contents[sprint_file] = read_yaml_fast(sprint_file) or {}

            modified_files = set()
            deleted_tickets: dict[str, dict] = {}

            for ticket_id in ticket_ids:
                found = False
                for sprint_file, data in sprint_contents.items():
                    if not isinstance(data, dict):
                        continue
                    sprint_data = data.get("sprint", data)
                    if not isinstance(sprint_data, dict):
                        sprint_data = data
                    tickets = sprint_data.get("tickets", {})
                    if isinstance(tickets, dict) and ticket_id in tickets:
                        deleted_tickets[ticket_id] = dict(tickets[ticket_id])
                        del tickets[ticket_id]
                        modified_files.add(sprint_file)
                        deleted.append(ticket_id)
                        found = True
                        break
                if not found:
                    not_found.append(ticket_id)

            # Write only the modified sprint files back to disk, exactly once!
            for sprint_file in modified_files:
                data = sprint_contents[sprint_file]
                self._write_yaml_atomic(sprint_file, data, allow_unicode=True)
                if hasattr(self, "_yaml_cache"):
                    self._yaml_cache.pop(str(sprint_file), None)
                from planfile.core.allocator_sprints import update_sprint_highwater_cache
                update_sprint_highwater_cache(sprint_file)

            from planfile.core.operational_dsl import line as operational_line
            for ticket_id in deleted:
                deleted_ticket = deleted_tickets[ticket_id]
                self._append_operational_line(operational_line(
                    kind="task", source="planfile.store", ticket_id=ticket_id,
                    actor="planfile.store", oql="ticket.delete",
                    uri=f"planfile://tickets/{ticket_id}/command/delete", mode="apply",
                    status="deleted", replayable=False, correlation_id=ticket_id,
                    data={"payload": {"name": deleted_ticket.get("name"), "status": deleted_ticket.get("status")}},
                ))
            self._finish_index_mutation(
                index_was_current,
                deletes=deleted,
            )

        return deleted, not_found


PlanfileStore = Store
