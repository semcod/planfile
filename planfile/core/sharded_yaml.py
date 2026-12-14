"""Sharded YAML ticket storage.

The engine deliberately operates on plain dictionaries. Validation and public
models stay in :mod:`planfile.core.store`, so changing the physical layout does
not change the ticket contract.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .allocator_sprints import (
    MAX_LOCKED_REBUILD_BYTES,
    SourceChangedError,
    record_highwater,
    records,
)
from .fastio import load_yaml_text, mirror_path, read_yaml_fast

SHARDED_YAML_SCHEMA = "planfile.sharded-yaml/v1"
SHARDED_ALLOCATOR_EVIDENCE_SCHEMA = "planfile.sharded-allocator-evidence/v1"
_NUMERIC_SUFFIX = re.compile(r"(\d+)$")

YamlWriter = Callable[..., None]


class ShardedYamlStorage:
    """Store sprint metadata separately from fixed-range ticket shards."""

    def __init__(
        self,
        sprints_dir: Path,
        yaml_writer: YamlWriter,
        *,
        shard_size: int = 100,
        custom_shards: int = 16,
    ) -> None:
        self.sprints_dir = Path(sprints_dir)
        self.yaml_writer = yaml_writer
        self.shard_size = max(1, int(shard_size))
        self.custom_shards = max(1, min(int(custom_shards), 256))

    def sprint_dir(self, sprint: str) -> Path:
        return self.sprints_dir / f"{sprint}.shards"

    def metadata_path(self, sprint: str) -> Path:
        return self.sprint_dir(sprint) / "metadata.yaml"

    def manifest_path(self, sprint: str) -> Path:
        return self.sprint_dir(sprint) / "manifest.json"

    def sprint_ids(self) -> list[str]:
        if not self.sprints_dir.exists():
            return []
        ids = [
            path.name[: -len(".shards")]
            for path in self.sprints_dir.glob("*.shards")
            if path.is_dir()
        ]
        return self._prioritize_sprints(ids)

    @staticmethod
    def _prioritize_sprints(sprints: list[str]) -> list[str]:
        order = {"current": 0, "backlog": 1}
        return sorted(set(sprints), key=lambda value: (order.get(value, 2), value))

    def shard_name(self, ticket_id: str) -> str:
        match = _NUMERIC_SUFFIX.search(str(ticket_id))
        if match:
            number = int(match.group(1))
            start = (number // self.shard_size) * self.shard_size
            end = start + self.shard_size - 1
            width = max(6, len(str(end)))
            return f"tickets-{start:0{width}d}-{end:0{width}d}.yaml"
        digest = hashlib.sha256(str(ticket_id).encode("utf-8")).digest()
        bucket = int.from_bytes(digest[:4], "big") % self.custom_shards
        return f"tickets-custom-{bucket:02x}.yaml"

    def shard_path(self, sprint: str, ticket_id: str) -> Path:
        return self.sprint_dir(sprint) / self.shard_name(ticket_id)

    def ticket_files(self, sprint: str) -> list[Path]:
        directory = self.sprint_dir(sprint)
        return sorted(directory.glob("tickets-*.yaml")) if directory.exists() else []

    def iter_ticket_shard_signatures(self) -> list[tuple[str, Path, list[int]]]:
        """Enumerate every shard YAML with its stat signature via os.scandir."""
        if not self.sprints_dir.exists():
            return []
        sprint_entries: list[tuple[str, str]] = []
        try:
            with os.scandir(self.sprints_dir) as it:
                for entry in it:
                    if entry.name.endswith(".shards") and entry.is_dir():
                        sprint_entries.append((entry.name[: -len(".shards")], entry.path))
        except OSError:
            return []
        order = {"current": 0, "backlog": 1}
        sprint_entries.sort(key=lambda item: (order.get(item[0], 2), item[0]))
        result: list[tuple[str, Path, list[int]]] = []
        for sprint_id, directory in sprint_entries:
            shards: list[tuple[str, str, list[int]]] = []
            try:
                with os.scandir(directory) as it:
                    for entry in it:
                        if not (entry.name.startswith("tickets-") and entry.name.endswith(".yaml") and entry.is_file()):
                            continue
                        try:
                            st = entry.stat()
                        except FileNotFoundError:
                            continue
                        sig = [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]
                        shards.append((entry.name, entry.path, sig))
            except FileNotFoundError:
                continue
            shards.sort(key=lambda item: item[0])
            for filename, raw_path, sig in shards:
                result.append((f"{sprint_id}/{filename}", Path(raw_path), sig))
        return result

    def storage_files(self, sprint: str) -> list[Path]:
        paths = [self.metadata_path(sprint), *self.ticket_files(sprint)]
        manifest = self.manifest_path(sprint)
        if manifest.exists():
            paths.append(manifest)
        return [path for path in paths if path.exists()]

    @staticmethod
    def _root(data: dict[str, Any] | None) -> dict[str, Any]:
        if not isinstance(data, dict):
            return {}
        root = data.get("sprint", data)
        return root if isinstance(root, dict) else {}

    @staticmethod
    def _tickets(data: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
        if not isinstance(data, dict):
            return {}
        root = data.get("tickets")
        if root is None:
            root = ShardedYamlStorage._root(data).get("tickets")
        return root if isinstance(root, dict) else {}

    def load_sprint(self, sprint: str) -> dict[str, Any]:
        metadata_data = read_yaml_fast(self.metadata_path(sprint)) or {}
        metadata = dict(self._root(metadata_data))
        tickets: dict[str, dict[str, Any]] = {}
        for path in self.ticket_files(sprint):
            tickets.update(self._tickets(read_yaml_fast(path)))
        metadata.setdefault("id", sprint)
        metadata.setdefault("name", sprint.replace("-", " ").title())
        metadata.setdefault("status", "active")
        metadata["tickets"] = tickets
        envelope = (
            metadata_data
            if isinstance(metadata_data, dict) and isinstance(metadata_data.get("sprint"), dict)
            else {}
        )
        return {**envelope, "sprint": metadata}

    def get_ticket(self, sprint: str, ticket_id: str) -> dict[str, Any] | None:
        data = read_yaml_fast(self.shard_path(sprint, ticket_id)) or {}
        ticket = self._tickets(data).get(ticket_id)
        return dict(ticket) if isinstance(ticket, dict) else None

    def locate_ticket(self, ticket_id: str) -> tuple[str, dict[str, Any]] | None:
        for sprint in self.sprint_ids():
            ticket = self.get_ticket(sprint, ticket_id)
            if ticket is not None:
                return sprint, ticket
        return None

    def ensure_sprint(
        self,
        sprint: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        path = self.metadata_path(sprint)
        if path.exists():
            return
        root = {
            "id": sprint,
            "name": sprint.replace("-", " ").title(),
            "status": "active",
            **(metadata or {}),
        }
        root.pop("tickets", None)
        self.yaml_writer(path, {"sprint": root}, allow_unicode=True)
        self._write_manifest(
            sprint,
            {
                "schema": SHARDED_YAML_SCHEMA,
                "sprint": sprint,
                "generation": 1,
                "shard_size": self.shard_size,
                "custom_shards": self.custom_shards,
                "ticket_count": 0,
                "shards": {},
            },
        )

    def upsert_ticket(
        self,
        sprint: str,
        ticket_id: str,
        ticket: dict[str, Any],
    ) -> None:
        self.upsert_tickets(sprint, {ticket_id: ticket})

    def upsert_tickets(
        self,
        sprint: str,
        incoming: dict[str, dict[str, Any]],
    ) -> None:
        if not incoming:
            return
        self.ensure_sprint(sprint)
        grouped: dict[Path, dict[str, dict[str, Any]]] = {}
        for ticket_id, ticket in incoming.items():
            grouped.setdefault(self.shard_path(sprint, ticket_id), {})[ticket_id] = ticket

        counts: dict[Path, int] = {}
        for path, additions in grouped.items():
            data = read_yaml_fast(path) or {"tickets": {}}
            tickets = self._tickets(data)
            tickets.update(additions)
            self.yaml_writer(path, {"tickets": tickets}, allow_unicode=True)
            counts[path] = len(tickets)

        manifest = self._read_manifest(sprint)
        if not self._valid_manifest(manifest, sprint):
            self._rebuild_manifest(sprint)
            return
        shards = dict(manifest["shards"])
        for path, count in counts.items():
            shards[path.name] = self._shard_manifest_entry(path, count)
        manifest.update(
            generation=int(manifest.get("generation", 0)) + 1,
            shard_size=self.shard_size,
            custom_shards=self.custom_shards,
            ticket_count=sum(int(item.get("count", 0)) for item in shards.values()),
            shards=shards,
        )
        self._write_manifest(sprint, manifest)

    def delete_ticket(self, sprint: str, ticket_id: str) -> dict[str, Any] | None:
        path = self.shard_path(sprint, ticket_id)
        data = read_yaml_fast(path) or {}
        tickets = self._tickets(data)
        removed = tickets.pop(ticket_id, None)
        if removed is None:
            return None
        if tickets:
            self.yaml_writer(path, {"tickets": tickets}, allow_unicode=True)
            count = len(tickets)
        else:
            path.unlink(missing_ok=True)
            mirror_path(path).unlink(missing_ok=True)
            count = 0
        self._update_manifest_for_shard(sprint, path, count)
        return dict(removed)

    def write_sprint(self, sprint: str, data: dict[str, Any]) -> None:
        root = dict(self._root(data))
        tickets = self._tickets(root)
        root.pop("tickets", None)
        root.setdefault("id", sprint)
        envelope = data if isinstance(data, dict) and isinstance(data.get("sprint"), dict) else {}
        self.yaml_writer(self.metadata_path(sprint), {**envelope, "sprint": root}, allow_unicode=True)

        grouped: dict[str, dict[str, dict[str, Any]]] = {}
        for ticket_id, ticket in tickets.items():
            grouped.setdefault(self.shard_name(ticket_id), {})[ticket_id] = ticket

        directory = self.sprint_dir(sprint)
        existing = {path.name: path for path in self.ticket_files(sprint)}
        for filename, shard_tickets in grouped.items():
            path = directory / filename
            current = self._tickets(read_yaml_fast(path)) if path.exists() else None
            if current != shard_tickets:
                self.yaml_writer(path, {"tickets": shard_tickets}, allow_unicode=True)
        for filename, path in existing.items():
            if filename in grouped:
                continue
            path.unlink(missing_ok=True)
            mirror_path(path).unlink(missing_ok=True)

        old = self._read_manifest(sprint)
        generation = int(old.get("generation", 0)) + 1
        self._write_manifest(
            sprint,
            {
                "schema": SHARDED_YAML_SCHEMA,
                "sprint": sprint,
                "generation": generation,
                "shard_size": self.shard_size,
                "custom_shards": self.custom_shards,
                "ticket_count": len(tickets),
                "shards": {
                    filename: self._shard_manifest_entry(
                        directory / filename,
                        len(shard_tickets),
                    )
                    for filename, shard_tickets in sorted(grouped.items())
                },
            },
        )

    def sprint_size(self, sprint: str) -> int:
        total = 0
        for path in self.storage_files(sprint):
            try:
                total += path.stat().st_size
            except OSError:
                continue
        return total

    def signature(self, sprint: str) -> tuple[tuple[str, int, int], ...]:
        result = []
        for path in self.storage_files(sprint):
            try:
                stat = path.stat()
                result.append((str(path), stat.st_mtime_ns, stat.st_size))
            except OSError:
                result.append((str(path), -1, -1))
        return tuple(result)

    def summary(self, sprint: str) -> dict[str, Any]:
        metadata = dict(self._root(read_yaml_fast(self.metadata_path(sprint)) or {}))
        manifest = self._read_manifest(sprint)
        if (
            not self._valid_manifest(manifest, sprint)
            or not self._manifest_matches_files(sprint, manifest)
        ):
            manifest = self._rebuild_manifest(sprint)
        declared_id = metadata.pop("id", None)
        metadata.pop("tickets", None)
        if declared_id and declared_id != sprint:
            metadata["declared_id"] = declared_id
        return metadata | {
            "id": sprint,
            "ticket_count": int(manifest.get("ticket_count", 0)),
        }

    def _read_manifest(self, sprint: str) -> dict[str, Any]:
        try:
            data = json.loads(self.manifest_path(sprint).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _valid_manifest(manifest: dict[str, Any], sprint: str) -> bool:
        return (
            manifest.get("schema") == SHARDED_YAML_SCHEMA
            and manifest.get("sprint") == sprint
            and isinstance(manifest.get("shards"), dict)
        )

    def _rebuild_manifest(self, sprint: str) -> dict[str, Any]:
        previous = self._read_manifest(sprint)
        shards = {}
        for path in self.ticket_files(sprint):
            shards[path.name] = self._shard_manifest_entry(
                path,
                len(self._tickets(read_yaml_fast(path))),
            )
        manifest = {
            "schema": SHARDED_YAML_SCHEMA,
            "sprint": sprint,
            "generation": int(previous.get("generation", 0)) + 1,
            "shard_size": self.shard_size,
            "custom_shards": self.custom_shards,
            "ticket_count": sum(item["count"] for item in shards.values()),
            "shards": shards,
        }
        self._write_manifest(sprint, manifest)
        return manifest

    def _update_manifest_for_shard(self, sprint: str, path: Path, count: int) -> None:
        manifest = self._read_manifest(sprint)
        if not self._valid_manifest(manifest, sprint):
            self._rebuild_manifest(sprint)
            return
        shards = dict(manifest["shards"])
        if count:
            shards[path.name] = self._shard_manifest_entry(path, count)
        else:
            shards.pop(path.name, None)
        manifest.update(
            generation=int(manifest.get("generation", 0)) + 1,
            shard_size=self.shard_size,
            custom_shards=self.custom_shards,
            ticket_count=sum(int(item.get("count", 0)) for item in shards.values()),
            shards=shards,
        )
        self._write_manifest(sprint, manifest)

    @staticmethod
    def _shard_manifest_entry(path: Path, count: int) -> dict[str, int]:
        try:
            stat = path.stat()
            return {
                "count": count,
                "mtime_ns": stat.st_mtime_ns,
                "size": stat.st_size,
            }
        except OSError:
            return {"count": count, "mtime_ns": -1, "size": -1}

    def _manifest_matches_files(self, sprint: str, manifest: dict[str, Any]) -> bool:
        files = {path.name: path for path in self.ticket_files(sprint)}
        shards = manifest.get("shards") or {}
        if set(files) != set(shards):
            return False
        for filename, path in files.items():
            item = shards.get(filename)
            if not isinstance(item, dict):
                return False
            try:
                stat = path.stat()
            except OSError:
                return False
            if (
                item.get("mtime_ns") != stat.st_mtime_ns
                or item.get("size") != stat.st_size
            ):
                return False
        return True

    def _write_manifest(self, sprint: str, manifest: dict[str, Any]) -> None:
        path = self.manifest_path(sprint)
        path.parent.mkdir(parents=True, exist_ok=True)
        content = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=str(path.parent),
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, path)
        finally:
            tmp_path.unlink(missing_ok=True)


def _path_signature(path: Path) -> list[int]:
    stat = path.stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


def _extract_shard_allocator_entry(
    path: Path,
    expected_sig: list[int],
    prefixes: set[str],
    *,
    max_rebuild_bytes: int | None = None,
) -> dict[str, Any]:
    """Parse one shard YAML directly and extract live dedupe rows and prefix highwaters."""
    if max_rebuild_bytes is not None and expected_sig[2] > max_rebuild_bytes:
        raise RuntimeError("allocator_evidence_changed_retry: " + path.name)
    if max_rebuild_bytes is None:
        text = path.read_text(encoding="utf-8")
    else:
        with path.open("rb") as stream:
            raw = stream.read(max_rebuild_bytes + 1)
        if len(raw) > max_rebuild_bytes:
            raise RuntimeError("allocator_evidence_changed_retry: " + path.name)
        text = raw.decode("utf-8")

    shard_records = list(records(load_yaml_text(text)))
    live_dedupe: list[dict[str, Any]] = []
    for row in shard_records:
        if str(row.get("status") or "") in {"done", "canceled"}:
            continue
        labels = [
            label
            for label in (row.get("labels") or [])
            if isinstance(label, str) and label.startswith("dedupe:")
        ]
        if labels:
            live_dedupe.append(
                {
                    "id": str(row.get("id") or ""),
                    "created_at": str(row.get("created_at") or ""),
                    "labels": labels,
                }
            )
    highwaters = {pfx: int(record_highwater(shard_records, pfx)) for pfx in sorted(prefixes)}
    if _path_signature(path) != expected_sig:
        raise SourceChangedError("Sharded sprint changed while rebuilding allocator evidence")
    return {
        "sig": list(expected_sig),
        "live_dedupe": live_dedupe,
        "highwaters": highwaters,
    }


class ShardedAllocatorEvidenceCache:
    """Checksummed, per-shard allocator evidence cache for dedupe and ID highwater."""

    def __init__(self, index_path: Path) -> None:
        self.index_path = Path(index_path)
        self._lock = threading.Lock()
        self._entries: dict[str, dict[str, Any]] | None = None
        self._disk_sig: list[int] | None = None

    @staticmethod
    def _digest(payload: dict[str, Any]) -> str:
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    @staticmethod
    def _valid_entry(entry: Any) -> bool:
        if not isinstance(entry, dict) or set(entry) != {"sig", "live_dedupe", "highwaters"}:
            return False
        sig = entry["sig"]
        if not (isinstance(sig, list) and len(sig) == 5 and all(type(item) is int for item in sig)):
            return False
        live_dedupe = entry["live_dedupe"]
        if not isinstance(live_dedupe, list):
            return False
        for row in live_dedupe:
            if not (
                isinstance(row, dict)
                and set(row) == {"id", "created_at", "labels"}
                and isinstance(row["id"], str)
                and isinstance(row["created_at"], str)
                and isinstance(row["labels"], list)
                and all(isinstance(lbl, str) and lbl.startswith("dedupe:") for lbl in row["labels"])
            ):
                return False
        highwaters = entry["highwaters"]
        if not isinstance(highwaters, dict):
            return False
        return all(
            isinstance(pfx, str) and type(val) is int and val >= 0
            for pfx, val in highwaters.items()
        )

    def _load_entries_unlocked(self) -> dict[str, dict[str, Any]]:
        try:
            disk_sig = _path_signature(self.index_path)
        except OSError:
            disk_sig = None
        if self._entries is not None and disk_sig == self._disk_sig:
            return self._entries
        loaded: dict[str, dict[str, Any]] = {}
        if disk_sig is not None:
            try:
                raw = json.loads(self.index_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    checksum = raw.pop("checksum", None)
                    entries = raw.get("entries")
                    if (
                        raw.get("schema") == SHARDED_ALLOCATOR_EVIDENCE_SCHEMA
                        and raw.get("version") == 1
                        and isinstance(entries, dict)
                        and checksum == self._digest(raw)
                        and all(isinstance(k, str) and self._valid_entry(v) for k, v in entries.items())
                    ):
                        loaded = entries
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                loaded = {}
        self._entries = loaded
        self._disk_sig = disk_sig
        return loaded

    def _save_entries_unlocked(self, entries: dict[str, dict[str, Any]]) -> None:
        payload: dict[str, Any] = {
            "schema": SHARDED_ALLOCATOR_EVIDENCE_SCHEMA,
            "version": 1,
            "entries": entries,
        }
        payload["checksum"] = self._digest(payload)
        temporary: Path | None = None
        try:
            self.index_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                prefix=f".{self.index_path.name}.",
                suffix=".tmp",
                dir=self.index_path.parent,
                delete=False,
            ) as stream:
                temporary = Path(stream.name)
                json.dump(payload, stream, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.index_path)
            self._disk_sig = _path_signature(self.index_path)
        except OSError:
            pass  # Optional derived cache failure must not prevent allocation.
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def prepare(self, storage: ShardedYamlStorage, prefix: str) -> dict[str, dict[str, Any]]:
        """Warm sharded allocator evidence outside the mutation lock."""
        with self._lock:
            base = dict(self._load_entries_unlocked())
        shards = storage.iter_ticket_shard_signatures()
        next_entries: dict[str, dict[str, Any]] = {}
        dirty = False
        seen: set[str] = set()
        for rel_key, path, sig in shards:
            seen.add(rel_key)
            entry = base.get(rel_key)
            if entry is not None and entry["sig"] == sig and prefix in entry["highwaters"]:
                next_entries[rel_key] = entry
                continue
            prefixes = {prefix}
            if entry is not None and entry["sig"] == sig:
                prefixes |= set(entry["highwaters"])
            try:
                next_entries[rel_key] = _extract_shard_allocator_entry(path, sig, prefixes)
                dirty = True
            except (SourceChangedError, FileNotFoundError):
                continue
        if len(base) != len(seen) or set(base) != seen:
            dirty = True
        with self._lock:
            self._entries = dict(next_entries)
            if dirty:
                self._save_entries_unlocked(self._entries)
        return dict(next_entries)

    def resolve_locked(
        self,
        storage: ShardedYamlStorage,
        prefix: str,
        *,
        prepared: dict[str, dict[str, Any]] | None = None,
        max_rebuild_bytes: int | None = MAX_LOCKED_REBUILD_BYTES,
    ) -> tuple[list[dict[str, Any]], int]:
        """Revalidate shard stat signatures under mutation lock and return (live_dedupe, highwater)."""
        if prepared is not None:
            base = dict(prepared)
        else:
            with self._lock:
                base = dict(self._load_entries_unlocked())
        shards = storage.iter_ticket_shard_signatures()
        resolved: dict[str, dict[str, Any]] = {}
        dirty = False
        for rel_key, path, sig in shards:
            entry = base.get(rel_key)
            if entry is not None and entry["sig"] == sig and prefix in entry["highwaters"]:
                resolved[rel_key] = entry
                continue
            prefixes = {prefix}
            if entry is not None and entry["sig"] == sig:
                prefixes |= set(entry["highwaters"])
            resolved[rel_key] = _extract_shard_allocator_entry(
                path,
                sig,
                prefixes,
                max_rebuild_bytes=max_rebuild_bytes,
            )
            dirty = True
        if set(base) != set(resolved):
            dirty = True
        live_rows = [
            {
                "id": row["id"],
                "created_at": row["created_at"],
                "labels": list(row["labels"]),
            }
            for entry in resolved.values()
            for row in entry["live_dedupe"]
        ]
        highest = max((entry["highwaters"][prefix] for entry in resolved.values()), default=0)
        with self._lock:
            self._entries = resolved
            if dirty:
                self._save_entries_unlocked(resolved)
        return live_rows, highest
