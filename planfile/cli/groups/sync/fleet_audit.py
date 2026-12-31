"""Read-only local fleet inventory. It never initializes a store or contacts a provider."""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, deque
from pathlib import Path
from typing import Any

import typer
import yaml

REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
TICKET_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
ACTIVE = frozenset({"open", "in_progress", "review", "blocked", "todo", "backlog", "active", "doing"})
HISTORY_PREFIXES = ("history-", "archive-")
PRUNE = frozenset({"archives", "archive", "fixtures", "examples", "node_modules", "vendor", "__pycache__", "worktrees"})
MAX_FILE_BYTES = 16 * 1024 * 1024


def integration_reason(ticket: dict[str, Any], integration: str) -> str:
    """Explain native selection. Missing integration is never implicit opt-in."""
    value = ticket.get("integration")
    if value is None or value == "" or value == []:
        return "missing_integration"
    if isinstance(value, str):
        return "explicit_integration" if value == integration else "other_integration"
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        return "invalid_integration"
    return "explicit_integration" if integration in value else "other_integration"


def _slug(value: Any) -> str | None:
    if isinstance(value, str) and REPO.fullmatch(value) and all(x not in {".", ".."} for x in value.split("/")):
        return value.lower()
    return None


def _safe_yaml(path: Path) -> dict[str, Any]:
    """Never use Store: opening an operational store can bootstrap writes."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("unreadable_store_file")
    result = yaml.safe_load(path.read_text(encoding="utf-8"))
    if result is None:
        return {}
    if not isinstance(result, dict):
        raise ValueError("invalid_store_mapping")
    return result


def _target_config(project: Path, store: Path) -> tuple[str | None, str]:
    # Only examine explicit repository fields. No .env reads, interpolation or tokens.
    slugs = set()
    invalid = False
    for folder in dict.fromkeys((project, store)):
        paths = sorted(set(folder.glob("*.planfile.yaml")) | set(folder.glob("*.planfile.yml")))
        for path in paths:
            if path.name.startswith("tickets."):
                continue
            try:
                data = _safe_yaml(path)
                integrations = data.get("integrations")
                gh = integrations.get("github") if isinstance(integrations, dict) else data.get("github")
                if not isinstance(gh, dict) or not gh.get("repo"):
                    continue
                value = _slug(gh["repo"])
                if value:
                    slugs.add(value)
                else:
                    invalid = True
            except (OSError, ValueError, UnicodeError, yaml.YAMLError):
                invalid = True
    if len(slugs) > 1 or invalid:
        return None, "ambiguous_or_unresolved_config"
    return (next(iter(slugs)), "configured_repository_unverified") if slugs else (None, "no_explicit_github_repository")


def _ticket_sources(store: Path) -> tuple[list[Path], int]:
    directory = store / "sprints"
    if directory.is_symlink() or not directory.is_dir():
        return [], 0
    files: list[Path] = []
    skipped = 0
    for p in sorted(directory.iterdir()):
        if p.is_symlink():
            skipped += 1
            continue
        if p.name.startswith(HISTORY_PREFIXES):
            skipped += 1
            continue
        if p.is_file() and p.suffix == ".yaml":
            files.append(p)
        elif p.is_dir() and p.name.endswith(".shards"):
            for shard in sorted(p.glob("tickets-*.yaml")):
                if shard.is_symlink():
                    skipped += 1
                else:
                    files.append(shard)
    return files, skipped


def _tickets_from_file(path: Path) -> dict[str, Any]:
    value = _safe_yaml(path)
    wrapped = value.get("sprint", value)
    if not isinstance(wrapped, dict):
        raise ValueError("invalid_sprint")
    tickets = wrapped.get("tickets", value.get("tickets", {}))
    if not isinstance(tickets, dict):
        raise ValueError("invalid_tickets")
    return tickets


def _ticket_target(ticket: dict[str, Any], config_repo: str | None, aggregate: bool) -> tuple[str | None, str]:
    """Read declared target hints, never infer from title or follow ticket-supplied paths."""
    from planfile.reconcile import _extract_repo_hints

    try:
        explicit_path, explicit_slug = _extract_repo_hints(ticket)
    except (TypeError, ValueError, AttributeError):
        return None, "invalid_ticket_target_metadata"
    if explicit_path:
        return None, "explicit_path_requires_local_verification"
    slug = _slug(explicit_slug)
    if explicit_slug and not slug:
        return None, "invalid_explicit_repository"
    sync = ticket.get("sync")
    gh = sync.get("github", {}) if isinstance(sync, dict) else {}
    if not isinstance(gh, dict):
        gh = {}
    mapped = _slug(gh.get("repository") or gh.get("repo"))
    if slug and mapped and slug != mapped:
        return None, "ticket_repository_conflict"
    if not aggregate and config_repo and (slug or mapped) and config_repo != (slug or mapped):
        return None, "store_ticket_repository_conflict"
    if slug or mapped:
        return slug or mapped, "explicit_ticket_repository_unverified"
    if config_repo and not aggregate:
        return config_repo, "configured_store_repository_unverified"
    return None, "target_repository_unspecified"


def _store_observation(root: Path, project: Path, store: Path, *, explicit: bool = False) -> dict[str, Any]:
    # Relative locator is local, not a globally durable identity or remote authorization.
    try:
        locator = store.relative_to(root).as_posix()
        output_locator = locator
    except ValueError:
        locator = str(store)
        output_locator = "explicit-operational-store"
    local_digest = hashlib.sha256(locator.encode()).hexdigest()
    is_git = (project / ".git").is_dir()
    aggregate = (project == root and not is_git) or (not is_git and not explicit)
    repo, config_status = _target_config(project, store)
    result: dict[str, Any] = {
        "store_locator": output_locator,
        "local_locator_sha256": local_digest,
        "scope": "explicit_operational" if explicit else "root" if project == root else "git_repository" if is_git else "container_or_non_git",
        "target_config": config_status,
        "configured_repository": repo,
        "read_only": True,
        "execute_allowed": False,
        "tickets": [],
        "counts": {},
    }
    sources, excluded = _ticket_sources(store)
    counts: Counter[str] = Counter({"historical_or_symlink_sources_excluded": excluded})
    records: dict[str, dict[str, Any]] = {}
    seen: set[str] = set()
    duplicates: set[str] = set()
    for path in sources:
        try:
            values = _tickets_from_file(path)
        except (OSError, ValueError, UnicodeError, yaml.YAMLError):
            counts["unreadable_sources"] += 1
            continue
        for key, value in values.items():
            ident = str(key)
            if ident in seen:
                duplicates.add(ident)
            seen.add(ident)
            if isinstance(value, dict):
                records.setdefault(ident, value)
            else:
                counts["invalid_ticket_records"] += 1
    for ident, ticket in sorted(records.items()):
        status = str(ticket.get("status", "open")).strip().lower().replace("-", "_")
        if status not in ACTIVE:
            counts["inactive_or_unknown_status"] += 1
            continue
        counts["active_records"] += 1
        integration = integration_reason(ticket, "github")
        target, target_status = _ticket_target(ticket, repo, aggregate)
        if ident in duplicates:
            target, target_status = None, "local_ticket_identity_collision"
        if ticket.get("id") is not None and str(ticket["id"]) != ident:
            target, target_status = None, "ticket_id_conflict"
        gh = ticket.get("sync")
        mapping = gh.get("github") if isinstance(gh, dict) else None
        raw_ref = mapping.get("id") or mapping.get("issue") if isinstance(mapping, dict) else None
        ref = str(raw_ref) if raw_ref is not None and str(raw_ref).isdigit() else None
        # This is a local reference claim, not a remote receipt.
        decision = "HOLD"
        counts[integration] += 1
        counts[target_status] += 1
        if ref:
            counts["existing_reference_local_only"] += 1
        if integration == "explicit_integration" and target and ident not in duplicates and target_status.endswith("_unverified") and not ref:
            counts["candidate_requires_authorized_readback"] += 1
        public_id = ident if TICKET_ID.fullmatch(ident) else "sha256:"+hashlib.sha256(ident.encode()).hexdigest()
        result["tickets"].append({"ticket_id":public_id,"ticket_status":status,"integration_status":integration,
                                  "repository_candidate":target,"repository_status":target_status,
                                  "local_issue_reference":ref,"reference_status":"UNVERIFIED_REMOTE" if ref else "NONE",
                                  "disposition":decision,"execution_allowed":False})
    result["counts"] = dict(sorted(counts.items()))
    return result


def audit_fleet_stores(root: Path, max_depth: int = 5, extra_stores: list[Path] | None = None,
                       max_directories: int = 50_000) -> dict[str, Any]:
    """Scan root and nested stores with explicit bounds, including aggregate folders."""
    root = Path(root).expanduser()
    if root.is_symlink() or not root.is_dir():
        raise ValueError("invalid_audit_root")
    root = root.resolve()
    queue = deque([(root, 0)])
    seen: set[Path] = set()
    stores: list[dict[str, Any]] = []
    pruned = Counter()
    visited = 0
    while queue and visited < max_directories:
        current, depth = queue.popleft()
        visited += 1
        try:
            if current.is_symlink():
                pruned["symlink_directory"] += 1
                continue
            store = current / ".planfile"
            if store.is_symlink():
                pruned["symlink_store"] += 1
            elif store.is_dir():
                seen.add(store)
                try:
                    stores.append(_store_observation(root, current, store))
                except OSError:
                    pruned["unreadable_store"] += 1
        except OSError:
            # Permission errors are a coverage gap, not an empty store or fatal global scan.
            pruned["unreadable_directory"] += 1
            continue
        if depth >= max_depth:
            pruned["depth_boundary_directories"] += 1
            continue
        try:
            for child in sorted(current.iterdir()):
                try:
                    if child.is_symlink():
                        pruned["symlink_directory"] += 1
                    elif child.is_dir():
                        if child.name.startswith(".") or child.name.lower() in PRUNE:
                            pruned["named_directory_excluded"] += 1
                        else:
                            queue.append((child, depth + 1))
                except OSError:
                    pruned["unreadable_directory"] += 1
        except OSError:
            pruned["unreadable_directory"] += 1
    for requested in extra_stores or []:
        candidate = Path(requested).expanduser()
        try:
            if candidate.name != ".planfile":
                candidate = candidate / ".planfile"
            if candidate.is_symlink() or not candidate.is_dir():
                pruned["explicit_store_unreadable"] += 1
                continue
            candidate = candidate.resolve()
            if candidate not in seen:
                seen.add(candidate)
                stores.append(_store_observation(root, candidate.parent, candidate, explicit=True))
        except OSError:
            pruned["explicit_store_unreadable"] += 1
    aggregate = Counter()
    for item in stores:
        aggregate.update(item["counts"])
    return {"schema":"planfile.fleet-audit/v1-proposal","status":"OBSERVATION_ONLY",
            "production_gate":"HOLD","execution_allowed":False,"remote_reads":0,"remote_writes":0,
            "stores":len(stores),"visited_directories":visited,"scan_complete_within_declared_bounds":not queue and not pruned["unreadable_directory"] and not pruned["unreadable_store"] and not pruned["explicit_store_unreadable"] and not aggregate["unreadable_sources"],
            "scope_limitations":dict(pruned),"counts":dict(sorted(aggregate.items())),"store_observations":stores}


def fleet_audit_cmd(
    root: str = typer.Argument(str(Path.home() / "github")),
    depth: int = typer.Option(5,"--depth",min=0,max=20),
    extra_store: list[str] | None = typer.Option(None,"--store",help="Explicit authorized operational store directory; do not bootstrap it."),
    max_directories: int = typer.Option(50_000,"--max-directories",min=1),
    summary: bool = typer.Option(False,"--summary",help="Omit per-ticket records in the output."),
) -> None:
    """Inventory local stores and explain omitted GitHub integration without syncing."""
    try:
        report=audit_fleet_stores(Path(root),depth,[Path(p) for p in (extra_store or [])],max_directories)
    except (OSError,ValueError):
        typer.echo(json.dumps({"schema":"planfile.fleet-audit/v1-proposal","status":"UNREADABLE","execution_allowed":False,"production_gate":"HOLD"}))
        raise typer.Exit(2) from None
    if summary:
        for observation in report["store_observations"]:
            observation.pop("tickets", None)
    typer.echo(json.dumps(report,ensure_ascii=False,sort_keys=True,indent=2))
