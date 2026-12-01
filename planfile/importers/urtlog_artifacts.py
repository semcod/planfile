"""Discover repository history and reuse immutable URTLog outputs in Planfile."""
from __future__ import annotations

import base64
import hashlib
import os
from contextlib import contextmanager
from pathlib import PurePosixPath

from planfile.importers.code2llm_importer import parse_code2llm_report
from planfile.urtlog_bridge import resolve_state_dir
from planfile.utils.repository import normalize_repository

MAX_ARTIFACT_BYTES = 2 * 1024 * 1024


@contextmanager
def artifact_access():
    """Use the host-configured URTLog identity and its normal read policy."""
    state_dir = resolve_state_dir()
    if state_dir is None or not (state_dir / "urilog.sqlite3").is_file():
        raise ValueError("Configure URTLOG_STATE_DIR for an existing URTLog store")
    try:
        from urtlog import AccessContext
        from urtlog.store import UrtLogStore
        from urtlog.vault import UrnVault
    except ImportError as exc:
        raise ValueError("The configured Planfile interpreter cannot import URTLog") from exc

    principal = os.environ.get("URTLOG_ARTIFACT_PRINCIPAL", "planfile").strip()
    if not principal:
        raise ValueError("URTLOG_ARTIFACT_PRINCIPAL must identify a caller")
    store = UrtLogStore(state_dir)
    try:
        yield store, UrnVault(state_dir / "vault", policy=store.policy), AccessContext(principal)
    finally:
        store.conn.close()


def repository_id(value: str) -> str:
    if not isinstance(value, str) or not (name := normalize_repository(value)):
        raise ValueError("repository is required")
    return name


def _outputs(event: dict) -> list[dict]:
    if event["kind"] != "log" or event["status"] != "succeeded":
        return []
    return [ref for ref in event["outputs"] if ref.get("digest") and not ref.get("redacted") and not ref.get("planned")]


def list_artifacts(repository: str, *, source: str | None = None, limit: int = 25) -> dict:
    repo = repository_id(repository)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    with artifact_access() as (store, _, ctx):
        events = store.query(ctx, repository=repo, source=source, limit=limit)

    rows = []
    for event in events:
        if "uri" in event.get("redacted_fields", ()):
            continue
        rows.append({
            **{key: event.get(key) for key in ("event_id", "source", "kind", "status", "urt", "summary", "causation_id")},
            "uri": event["uri"]["raw"],
            "artifacts": _outputs(event),
        })
    return {"repository": repo, "events": rows}


def _read_artifact(repository: str, event_id: str, urn: str, digest: str) -> tuple[bytes, dict, dict]:
    repo = repository_id(repository)
    if not all(isinstance(value, str) and value for value in (event_id, urn, digest)):
        raise ValueError("event_id, urn and digest are required")
    with artifact_access() as (store, vault, ctx):
        record = store.get_record(event_id)
        if record is None or record.repository != repo:
            raise PermissionError("Artifact is unavailable in this repository")
        event = store.policy.project_record(record, ctx)
        if event is None or "uri" in event.get("redacted_fields", ()):
            raise PermissionError("Artifact is unavailable in this repository")
        ref = next((ref for ref in _outputs(event) if ref["urn"] == urn and ref["digest"] == digest), None)
        if ref is None:
            raise PermissionError("Artifact is unavailable in this repository")
        if (ref.get("size_bytes") or 0) > MAX_ARTIFACT_BYTES:
            raise ValueError("Artifact exceeds the 2 MiB MCP response limit")
        raw, meta = vault.get(urn, ctx, run_id=record.run_id)
        if meta["digest"] != digest:
            raise ValueError("Vault artifact digest differs from the event output")
        if len(raw) > MAX_ARTIFACT_BYTES:
            raise ValueError("Artifact exceeds the 2 MiB MCP response limit")
    return raw, {**ref, "media_type": meta["media_type"], "size_bytes": len(raw)}, event


def read_artifact(repository: str, event_id: str, urn: str, digest: str) -> dict:
    raw, ref, event = _read_artifact(repository, event_id, urn, digest)
    try:
        content, encoding = raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        content, encoding = base64.b64encode(raw).decode("ascii"), "base64"
    return {"repository": event["repository"], "event_id": event_id, "artifact": ref,
            "encoding": encoding, "content": content}


def _relative_path(raw: str) -> PurePosixPath:
    path = PurePosixPath(raw)
    if path.is_absolute() or "\\" in raw or ":" in raw or ".." in path.parts:
        raise ValueError("Invalid relative path in the code2llm artifact")
    return path


def code2llm_candidates(repository: str, event_id: str, urn: str, digest: str, *, sprint: str = "backlog") -> list[dict]:
    raw, _, event = _read_artifact(repository, event_id, urn, digest)
    if event["source"] != "code2llm":
        raise ValueError("Expected a code2llm output event")
    repo = event["repository"]
    metadata = event["metadata"]
    scope = _relative_path(str(metadata.get("scope") or "."))
    candidates = parse_code2llm_report(raw, sprint=sprint)
    for ticket in candidates:
        context = ticket["source"]["context"]
        context.update(repository=repo, urtlog_event_id=event_id, artifact_urn=urn, artifact_digest=digest)
        if metadata.get("revision"):
            context["artifact_revision"] = metadata["revision"]
        if scope.parts:
            context["artifact_scope"] = scope.as_posix()
        if "files" in ticket:
            paths = [_relative_path(value) for value in ticket["files"]]
            ticket["files"] = [(path if path.is_relative_to(scope) else scope / path).as_posix() for path in paths]
        finding = context.get("dedupe_key") or hashlib.sha256(ticket["name"].encode()).hexdigest()[:20]
        key = f"urtlog-code2llm:{repo}:{scope.as_posix()}:{finding}"
        context["dedupe_key"] = key
        ticket["labels"] = [label for label in ticket["labels"] if not label.startswith("dedupe:")]
        ticket["dedupe_key"] = key
    return candidates
