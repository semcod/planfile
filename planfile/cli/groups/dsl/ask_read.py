"""Read ticket snapshots without creating a queue, repairing an index or running a shell."""

from __future__ import annotations

import re
from importlib import import_module
from pathlib import Path

import yaml

from planfile.core.store_tickets import TicketStoreMixin
from planfile.project_paths import (
    canonical_project_root,
    is_operational_store_enabled,
    project_repository,
    resolve_operational_base_dir,
    resolve_primary_project_root,
)

from .preview import _LISTS, _SHOW, preview


def queue_path(project: str) -> Path:
    start = Path(project).resolve()
    if not start.is_dir():
        raise ValueError(f"Brak katalogu projektu: {start}")
    root = canonical_project_root(start)
    if is_operational_store_enabled(root):
        base = resolve_operational_base_dir(root)
    else:
        base = root / ".planfile"
        if not (base / "sprints").exists():
            primary = resolve_primary_project_root(root)
            project_repository(primary)
            base = primary / ".planfile"
    if base.is_symlink() or (base / "sprints").is_symlink():
        raise ValueError("Kolejka nie może być dowiązaniem.")
    if not (base / "config.yaml").is_file() or not (base / "sprints").is_dir():
        raise ValueError(
            f"Brak kolejki Planfile w {base}. Wskaż istniejący projekt przez --project."
        )
    return base


def _load(path: Path) -> dict:
    if path.is_symlink():
        raise ValueError(f"Nieobsługiwane dowiązanie: {path.name}")
    doc = yaml.load(
        path.read_text(encoding="utf-8"), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    )
    if not isinstance(doc, dict):
        raise ValueError(f"Nieprawidłowy plik: {path.name}")
    return doc


def _sprints(base: Path, lookup: bool):
    storage = _load(base / "config.yaml").get("storage") or {}
    backend = storage.get("backend", "single-yaml") if isinstance(storage, dict) else None
    directory = base / "sprints"
    if backend == "sharded-yaml":
        dirs = sorted(directory.glob("*.shards")) if lookup else [directory / "current.shards"]
        for folder in dirs:
            if folder.is_symlink() or not (folder / "metadata.yaml").is_file():
                raise ValueError(f"Brak metadanych sprintu: {folder.name}")
            yield from sorted(folder.glob("tickets-*.yaml"))
    elif backend == "single-yaml":
        if lookup:
            yield from sorted(directory.glob("*.yaml"))
        else:
            yield directory / "current.yaml"
    else:
        raise ValueError("Nieobsługiwany format kolejki Planfile")


def read(plan: dict) -> dict:
    base = queue_path(plan["cwd"])
    key = plan["operation"].removeprefix("planfile.ticket.")
    lookup = key == "show"
    target = plan["argv"][-1]
    result = []
    parser = TicketStoreMixin()
    for path in _sprints(base, lookup):
        raw = _load(path)
        root = raw.get("sprint", raw)
        if not isinstance(root, dict) or (
            "tickets" in root and not isinstance(root["tickets"], dict)
        ):
            raise ValueError(f"Nieprawidłowy sprint: {path.name}")
        items = parser._tickets_from_sprint_data(root)
        if root.get("tickets") and len(items) != len(root["tickets"]):
            raise ValueError(f"Niekompletne dane zadań w {path.name}")
        for ticket in items:
            if lookup and ticket.id != target:
                continue
            status = ticket.status.value
            if not lookup and key not in {"all", status}:
                continue
            row = {"id": ticket.id, "status": status, "name": ticket.name}
            if lookup:
                row["description"] = ticket.description or ""
            result.append(row)
    if lookup and len(result) != 1:
        raise ValueError(f"Zadanie {target}: znaleziono {len(result)} dopasowań.")
    return {**plan, "executed": True, "queue": str(base), "tickets": result, "count": len(result)}


def _local_choice(query: str) -> str:
    # Only a small vocabulary of read paraphrases reaches loopback. Never send ticket data.
    text = query.casefold().strip().removesuffix("?")
    words = set(text.split())
    allowed = set(
        (
            "co jest do zrobienia jakie mam zadania czeka na przegląd w toku "
            "zostało skończone zablokowane what tasks are left to do in progress "
            "waiting for review blocked finished which tickets pending"
        ).split()
    )
    if len(words) < 2 or not words <= allowed or len(text) > 120 or not text.isprintable():
        raise ValueError(
            "Nieznane zapytanie. Użyj 'pokaż otwarte zadania' lub 'show ticket PLF-007'."
        )
    try:
        decision = import_module("apifit.decision")
        options = {k: " / ".join(v) for k, v in _LISTS.items() if k != "all"}
        options["open"] += " / do zrobienia / pending"
        options["reject"] = "unclear or unrelated request"
        question = {
            "type": "choice",
            "instructions": "Select the requested ticket status. Reject ambiguous input.",
            "criteria": options,
        }
        answer = decision._request(
            {"model": decision.MODEL, "state": text, "questions": {"operation": question}}
        )
        return decision._verify(answer, options)
    except (ImportError, AttributeError, ValueError) as exc:
        raise ValueError("Nie udało się ustalić filtra. Podaj status zadania.") from exc


def resolve(query: str, project: str, *, allow_model: bool, require_package: bool) -> dict:
    try:
        return preview(query, project)
    except ValueError as exc:
        if isinstance(exc.__cause__, ModuleNotFoundError) and not require_package:
            # The base Planfile distribution can still read its own exact prompts.
            text = query.strip().removesuffix("?")
            for key, aliases in _LISTS.items():
                if text.casefold() in aliases:
                    return {
                        "schema": "planfile.ask/v1",
                        "operation": f"planfile.ticket.{key}",
                        "argv": ["planfile", "ticket", "list", "--status", key],
                        "cwd": project,
                        "executed": False,
                        "source": "native",
                    }
            for pattern in _SHOW:
                match = re.fullmatch(
                    pattern.replace("{id}", "([a-z0-9][a-z0-9_-]{0,127})"), text, re.I | re.ASCII
                )
                if match:
                    return {
                        "schema": "planfile.ask/v1",
                        "operation": "planfile.ticket.show",
                        "argv": ["planfile", "ticket", "show", match[1]],
                        "cwd": project,
                        "executed": False,
                        "source": "native",
                    }
        if not allow_model or getattr(exc, "code", None) != "unknown_intent":
            raise
    key = _local_choice(query)
    return {**preview(_LISTS[key][0], project), "source": "d1:2b"}


def render(data: dict) -> str:
    if not data["executed"]:
        return f"Podgląd (cwd={data['cwd']!r})\n" + " ".join(data["argv"])
    lines = [f"Kolejka: {data['queue']} · zadania: {data['count']}"]
    for row in data["tickets"]:
        lines.append(f"{row['id']}  [{row['status']}]  {row['name']}")
        if row.get("description"):
            lines.append(row["description"])
    return "".join(c if c.isprintable() or c == "\n" else " " for c in "\n".join(lines))
