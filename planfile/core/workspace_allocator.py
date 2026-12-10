"""Opt-in high-water allocator shared by the Planfile stores of one workspace.

Each repository keeps its own ``next_id``, so two repositories using the same
prefix hand out the same ``PLF-N`` to different tickets. When
``workspace_allocator`` in ``.planfile/config.yaml`` names a shared file, every
reservation also passes through that file under an exclusive lock and starts
above the highest number any participating store has taken. Numbers are never
returned or reused; a failed local write only leaves a gap. The allocator fails
closed: a corrupt, foreign or unlockable file refuses allocation instead of
silently falling back to the repository-local counter.
"""
from __future__ import annotations

import json
import math
import time
from collections.abc import Iterable
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from planfile.core.fastio import _atomic_write_text

SCHEMA = "planfile.workspace-allocator/v1"
LOCK_TIMEOUT_SECONDS = 30.0


class WorkspaceAllocatorError(RuntimeError):
    """The shared allocator refused to reserve or report identifiers."""


def resolve_path(value: str, project_dir: Path) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise WorkspaceAllocatorError("workspace_allocator_path_invalid")
    path = Path(value.strip()).expanduser()
    return path if path.is_absolute() else (Path(project_dir) / path)


class WorkspaceAllocator:
    def __init__(self, path: Path, *, timeout_seconds: float = LOCK_TIMEOUT_SECONDS):
        timeout = float(timeout_seconds)
        if not math.isfinite(timeout) or timeout < 0:
            raise WorkspaceAllocatorError("workspace_allocator_timeout_invalid")
        self.path = Path(path).absolute()
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        self.timeout_seconds = timeout

    @classmethod
    def from_config(cls, value: str, project_dir: Path) -> WorkspaceAllocator:
        return cls(resolve_path(value, project_dir))

    @contextmanager
    def _locked(self):
        try:
            import fcntl
        except ImportError as error:
            raise WorkspaceAllocatorError("workspace_allocator_lock_unsupported") from error
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+", encoding="utf-8") as handle:
            deadline = time.monotonic() + self.timeout_seconds
            while True:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except (BlockingIOError, InterruptedError):
                    if time.monotonic() >= deadline:
                        raise WorkspaceAllocatorError(
                            f"workspace_allocator_lock_timeout path={self.lock_path}; "
                            "inspect the owner, do not remove the lock"
                        ) from None
                    time.sleep(0.05)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _read(self) -> dict:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {"schema": SCHEMA, "prefixes": {}}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as error:
            raise WorkspaceAllocatorError("workspace_allocator_state_corrupt") from error
        if not isinstance(data, dict):
            raise WorkspaceAllocatorError("workspace_allocator_state_corrupt")
        prefixes = data.get("prefixes")
        if data.get("schema") != SCHEMA or not isinstance(prefixes, dict):
            raise WorkspaceAllocatorError("workspace_allocator_state_corrupt")
        for entry in prefixes.values():
            value = entry.get("highwater") if isinstance(entry, dict) else None
            if type(value) is not int or value < 0:
                raise WorkspaceAllocatorError("workspace_allocator_state_corrupt")
        return data

    def _write(self, data: dict) -> None:
        _atomic_write_text(self.path, json.dumps(data, indent=2, sort_keys=True) + "\n")

    @staticmethod
    def _stamp(entry: dict, highwater: int, project: str) -> None:
        entry["highwater"] = highwater
        entry["last_project"] = project
        entry["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def highwater(self, prefix: str) -> int:
        with self._locked():
            entry = self._read()["prefixes"].get(prefix) or {}
        return int(entry.get("highwater", 0))

    def reserve(self, prefix: str, first: int, count: int, *, project: str) -> int:
        """Return the first of ``count`` numbers above both ``first - 1`` and the shared high-water."""
        if type(first) is not int or first < 1 or type(count) is not int or count < 1:
            raise WorkspaceAllocatorError("workspace_allocator_request_invalid")
        with self._locked():
            data = self._read()
            entry = data["prefixes"].setdefault(prefix, {})
            start = max(first, int(entry.get("highwater", 0)) + 1)
            self._stamp(entry, start + count - 1, project)
            self._write(data)
        return start

    def seed(self, prefix: str, highwater: int, *, project: str) -> int:
        """Raise the shared high-water to at least ``highwater``; never lowers it."""
        if type(highwater) is not int or highwater < 0:
            raise WorkspaceAllocatorError("workspace_allocator_request_invalid")
        with self._locked():
            data = self._read()
            entry = data["prefixes"].setdefault(prefix, {})
            current = int(entry.get("highwater", 0))
            if highwater > current:
                self._stamp(entry, highwater, project)
                self._write(data)
                return highwater
        return current


def ticket_ids(project_dir: Path) -> set[str]:
    from planfile.core.store import Store

    return {
        str(record["id"])
        for record in Store(project_dir).ticket_records(sprint="all")
        if isinstance(record, dict) and record.get("id")
    }


def find_collisions(project_dirs: Iterable[Path], *, prefix: str | None = None) -> list[dict]:
    """Report every ticket ID that exists in more than one project."""
    owners: dict[str, list[str]] = {}
    for project_dir in project_dirs:
        for ident in ticket_ids(Path(project_dir)):
            if prefix is None or ident.startswith(f"{prefix}-"):
                owners.setdefault(ident, []).append(str(project_dir))
    return [
        {"ticket": ident, "projects": sorted(projects)}
        for ident, projects in sorted(owners.items())
        if len(projects) > 1
    ]
