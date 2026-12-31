"""Read-only local fleet inventory. It never initializes a store or contacts a provider."""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter, deque
from pathlib import Path
from typing import Any

import typer
import yaml

from planfile.core.fastio import FastLoader
from planfile.project_paths import OPERATIONAL_RECEIPT_FILENAME

REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
TICKET_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
NUMERIC_ID = re.compile(r"[1-9][0-9]*")
REPO_KEY = re.compile(r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#([1-9][0-9]*)")
ACTIVE = frozenset({"open", "in_progress", "review", "blocked", "todo", "backlog", "active", "doing"})
HISTORY_PREFIXES = ("history-", "archive-")
PRUNE = frozenset({"archives", "archive", "fixtures", "examples", "node_modules", "vendor", "__pycache__", "worktrees"})
MAX_FILE_BYTES = 16 * 1024 * 1024
REFERENCE_VERIFICATION_LEVELS = ("NONE", "UNVERIFIED_REMOTE", "CONFLICT", "INDEPENDENTLY_VERIFIED")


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


def _numeric_id(value: Any) -> str | None:
    """Return a normalized positive integer string, rejecting booleans and non-digits."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return str(value) if value > 0 else None
    if isinstance(value, str):
        text = value.strip()
        return text if NUMERIC_ID.fullmatch(text) else None
    return None


def _canonical_store_identity(store: Path) -> str:
    """Derive non-secret 16-char store identity matching SyncState.store_identity."""
    receipt_path = store / OPERATIONAL_RECEIPT_FILENAME
    canonical = store.resolve()
    try:
        if not receipt_path.is_symlink() and receipt_path.is_file() and receipt_path.stat().st_size <= MAX_FILE_BYTES:
            data = json.loads(receipt_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                raw = data.get("canonical_planfile_dir")
                if isinstance(raw, str) and raw.strip():
                    canonical = Path(raw).resolve()
    except (OSError, ValueError, UnicodeError):
        pass
    return hashlib.sha256(str(canonical).encode("utf-8")).hexdigest()[:16]


def _read_github_state(store: Path) -> dict[str, Any]:
    """Read sync/github.state.yaml without initializing locks or mutating the store."""
    state_path = store / "sync" / "github.state.yaml"
    base: dict[str, Any] = {
        "status": "absent",
        "schema": None,
        "repository": None,
        "repository_aliases": (),
        "repository_invalid": False,
        "repository_id": None,
        "repository_id_status": "missing",
        "ticket_map": {},
        "invalid_map_entries": set(),
    }
    try:
        if state_path.is_symlink():
            return {**base, "status": "unreadable"}
        if not state_path.exists():
            return base
        data = _safe_yaml(state_path)
    except (OSError, ValueError, UnicodeError, yaml.YAMLError):
        return {**base, "status": "unreadable"}

    raw_repo = data.get("repository")
    repo_slug = _slug(raw_repo) if raw_repo is not None else None
    repo_invalid = raw_repo is not None and repo_slug is None

    raw_repo_id = data.get("repository_id")
    if raw_repo_id is None:
        repo_id = None
        repo_id_status = "missing"
    else:
        repo_id = _numeric_id(raw_repo_id)
        repo_id_status = "valid" if repo_id is not None else "invalid"

    aliases: list[str] = []
    raw_aliases = data.get("repository_aliases")
    if isinstance(raw_aliases, list):
        for item in raw_aliases[:16]:
            slug = _slug(item)
            if slug and slug not in aliases:
                aliases.append(slug)

    raw_map = data.get("ticket_map")
    ticket_map: dict[str, str] = {}
    invalid_entries: set[str] = set()
    if raw_map is not None:
        if not isinstance(raw_map, dict):
            return {
                **base,
                "status": "invalid",
                "schema": str(data["schema"]) if isinstance(data.get("schema"), str) else None,
                "repository": repo_slug,
                "repository_aliases": tuple(aliases),
                "repository_invalid": repo_invalid,
                "repository_id": repo_id,
                "repository_id_status": repo_id_status,
            }
        for key, value in raw_map.items():
            ident = str(key)
            ref = _numeric_id(value)
            if ref is None:
                invalid_entries.add(ident)
            else:
                ticket_map[ident] = ref

    return {
        "status": "ok",
        "schema": str(data["schema"]) if isinstance(data.get("schema"), str) else None,
        "repository": repo_slug,
        "repository_aliases": tuple(aliases),
        "repository_invalid": repo_invalid,
        "repository_id": repo_id,
        "repository_id_status": repo_id_status,
        "ticket_map": ticket_map,
        "invalid_map_entries": invalid_entries,
    }


def _safe_yaml(path: Path) -> dict[str, Any]:
    """Never use Store: opening an operational store can bootstrap writes."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("unreadable_store_file")
    result = yaml.load(path.read_text(encoding="utf-8"), Loader=FastLoader)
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
    store_identity = _canonical_store_identity(store)
    gh_state = _read_github_state(store)
    allowed_state_repos = {
        r for r in (gh_state["repository"], *gh_state["repository_aliases"]) if r
    }
    state_config_conflict = bool(
        not aggregate
        and gh_state["status"] == "ok"
        and repo
        and allowed_state_repos
        and repo not in allowed_state_repos
    )
    result: dict[str, Any] = {
        "store_locator": output_locator,
        "store_identity": store_identity,
        "local_locator_sha256": local_digest,
        "scope": "explicit_operational" if explicit else "root" if project == root else "git_repository" if is_git else "container_or_non_git",
        "target_config": config_status,
        "configured_repository": repo,
        "github_state": {
            "status": gh_state["status"],
            "schema": gh_state["schema"],
            "repository": gh_state["repository"],
            "repository_id": gh_state["repository_id"],
            "repository_id_status": gh_state["repository_id_status"],
            "mapped_tickets": len(gh_state["ticket_map"]),
            "invalid_map_entries": len(gh_state["invalid_map_entries"]),
        },
        "read_only": True,
        "execute_allowed": False,
        "tickets": [],
        "counts": {},
    }
    sources, excluded = _ticket_sources(store)
    counts: Counter[str] = Counter({"historical_or_symlink_sources_excluded": excluded})
    if gh_state["status"] in {"unreadable", "invalid"}:
        counts[f"github_state_{gh_state['status']}"] += 1
    if gh_state["repository_id_status"] == "invalid":
        counts["state_repository_id_invalid"] += 1
    if state_config_conflict:
        counts["state_config_repository_conflict"] += 1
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
        workspace_local_only = bool(isinstance(mapping, dict) and mapping.get("workspace_local_only") is True)
        if workspace_local_only:
            counts["workspace_local_only"] += 1
        ticket_ref_repo: str | None = None
        ticket_ref: str | None = None
        if isinstance(mapping, dict):
            ticket_ref = _numeric_id(mapping.get("id") or mapping.get("issue"))
            ticket_ref_repo = _slug(mapping.get("repository") or mapping.get("repo"))
            raw_key = mapping.get("key")
            if isinstance(raw_key, str):
                m_key = REPO_KEY.fullmatch(raw_key.strip())
                if m_key:
                    if ticket_ref_repo is None:
                        ticket_ref_repo = _slug(m_key.group(1))
                    if ticket_ref is None:
                        ticket_ref = m_key.group(2)
        state_ref = gh_state["ticket_map"].get(ident)
        state_entry_invalid = ident in gh_state["invalid_map_entries"]
        state_repo_conflict = bool(
            gh_state["status"] == "ok"
            and allowed_state_repos
            and (
                state_config_conflict
                or (target and target not in allowed_state_repos)
                or (ticket_ref_repo and ticket_ref_repo not in allowed_state_repos)
            )
        )
        state_id_invalid = gh_state["repository_id_status"] == "invalid" or gh_state["repository_invalid"]

        # Classify local link vs conflict vs missing without ever claiming remote verification.
        ref: str | None = None
        reference_source = "none"
        local_link_kind = "none"
        reference_status = "NONE"
        if ticket_ref and state_ref:
            reference_source = "ticket_and_state_map"
            if ticket_ref != state_ref:
                ref = None
                reference_status = "CONFLICT"
                local_link_kind = "issue_id_conflict"
            elif state_repo_conflict or state_id_invalid or ident in duplicates:
                ref = state_ref
                reference_status = "CONFLICT"
                local_link_kind = "state_repository_conflict" if state_repo_conflict else "state_identity_conflict"
            else:
                ref = ticket_ref
                reference_status = "UNVERIFIED_REMOTE"
                local_link_kind = "matched_local_sources"
        elif ticket_ref:
            ref = ticket_ref
            reference_source = "ticket"
            if state_entry_invalid:
                reference_status = "CONFLICT"
                local_link_kind = "invalid_state_map_entry"
            elif ticket_ref_repo and target and ticket_ref_repo != target:
                reference_status = "CONFLICT"
                local_link_kind = "ticket_repository_conflict"
            else:
                reference_status = "UNVERIFIED_REMOTE"
                local_link_kind = "ticket_field_only"
        elif state_ref:
            ref = state_ref
            reference_source = "github_state_map"
            if state_repo_conflict or state_id_invalid or ident in duplicates:
                reference_status = "CONFLICT"
                local_link_kind = "state_repository_conflict" if state_repo_conflict else "state_identity_conflict"
                if state_repo_conflict:
                    target_status = "state_repository_conflict"
            else:
                reference_status = "UNVERIFIED_REMOTE"
                local_link_kind = "state_map_only"
                if target is None and not aggregate and gh_state["repository"]:
                    target = gh_state["repository"]
                    target_status = "state_repository_unverified"
        elif state_entry_invalid:
            reference_source = "github_state_map"
            reference_status = "CONFLICT"
            local_link_kind = "invalid_state_map_entry"

        # This is a local reference claim, not a remote receipt.
        decision = "HOLD"
        counts[integration] += 1
        counts[target_status] += 1
        if reference_status == "UNVERIFIED_REMOTE" and ref:
            counts["existing_reference_local_only"] += 1
            if reference_source == "github_state_map":
                counts["existing_reference_from_state_map_only"] += 1
            elif reference_source == "ticket_and_state_map":
                counts["existing_reference_matched_sources"] += 1
        elif reference_status == "CONFLICT":
            counts["existing_reference_conflict"] += 1
        elif reference_status == "NONE":
            counts["missing_local_reference"] += 1
        if (
            integration == "explicit_integration"
            and target
            and ident not in duplicates
            and target_status.endswith("_unverified")
            and not ref
            and not workspace_local_only
            and reference_status == "NONE"
        ):
            counts["candidate_requires_authorized_readback"] += 1
        public_id = ident if TICKET_ID.fullmatch(ident) else "sha256:"+hashlib.sha256(ident.encode()).hexdigest()
        result["tickets"].append({
            "ticket_id": public_id,
            "ticket_status": status,
            "integration_status": integration,
            "repository_candidate": target,
            "repository_status": target_status,
            "repository_id": gh_state["repository_id"],
            "repository_id_status": gh_state["repository_id_status"],
            "store_identity": store_identity,
            "workspace_local_only": workspace_local_only,
            "local_issue_reference": ref,
            "ticket_issue_reference": ticket_ref,
            "state_issue_reference": state_ref,
            "reference_source": reference_source,
            "local_link_kind": local_link_kind,
            "reference_status": reference_status,
            "duplicate_creation_proposed": False,
            "disposition": decision,
            "execution_allowed": False,
        })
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
            # The directory listing already knows each type, so no file needs its own stat.
            with os.scandir(current) as entries:
                children = sorted(entries, key=lambda entry: entry.name)
            for child in children:
                try:
                    if child.is_symlink():
                        pruned["symlink_directory"] += 1
                    elif child.is_dir():
                        if child.name.startswith(".") or child.name.lower() in PRUNE:
                            pruned["named_directory_excluded"] += 1
                        else:
                            queue.append((current / child.name, depth + 1))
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
            "reference_verification_levels":list(REFERENCE_VERIFICATION_LEVELS),"duplicate_proposals":0,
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
