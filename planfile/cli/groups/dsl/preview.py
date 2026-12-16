"""Non-executing ApiFit profile for the ticket reader in the current sprint."""

from __future__ import annotations

import re
from importlib import import_module
from typing import Any

# Keep the operation names independent of translations and CLI order.
_LISTS = {
    "open": ("pokaż otwarte zadania", "show open tickets"),
    "in_progress": ("pokaż zadania w toku", "show tickets in progress"),
    "review": ("pokaż zadania do przeglądu", "show tickets in review"),
    "blocked": ("pokaż zablokowane zadania", "show blocked tickets"),
    "done": ("pokaż ukończone zadania", "show completed tickets"),
    "all": ("pokaż wszystkie zadania", "show all tickets"),
}
_SHOW = ("pokaż zadanie {id}", "show ticket {id}")


def registry() -> dict[str, Any]:
    endpoints = []
    for key, (pl, en) in {**_LISTS, "show": _SHOW}.items():
        suffix = "show {id}" if key == "show" else f"list --status {key}"
        endpoints.append({
            "id": f"planfile.ticket.{key}",
            "service": "planfile",
            "title": suffix,
            "protocol": "cli",
            "readOnly": True,
            "effects": ["read"],
            "requiresConfirmation": False,
            "cli": {"binary": "planfile", "commandTemplate": f"planfile ticket {suffix}"},
            "parameters": (
                [{"name": "id", "location": "arg", "type": "string", "required": True}]
                if key == "show" else []
            ),
            "nlIntents": [{"lang": "pl", "phrases": [pl]}, {"lang": "en", "phrases": [en]}],
        })
    return {
        "schema": "wellmanifest.api-registry/v1",
        "version": "1.0.0",
        "services": [{"id": "planfile", "name": "Planfile", "protocol": "cli"}],
        "endpoints": endpoints,
    }


def preview(query: str, project: str) -> dict[str, Any]:
    """The CLI discovers projects by cwd. Never interpolate a project path into a command."""
    if not project or not project.isprintable():
        raise ValueError("Invalid project directory")
    try:
        api = import_module("apifit.ask")
    except ModuleNotFoundError as exc:
        if exc.name not in ("apifit", "apifit.ask"):
            raise
        raise ValueError("--preview requires the optional ApiFit wheel (tests/apifit/requirements.txt)") from exc

    result = api.ask(query, registry())
    invalid = "Invalid ApiFit ticket preview"
    if (
        not isinstance(result, dict)
        or result.get("schema") != "apifit/ask/v1"
        or result.get("executed") is not False
    ):
        raise ValueError(invalid)
    operation = result.get("operation")
    if operation == "planfile.ticket.show":
        ticket = query.strip().removesuffix("?").split()[-1]
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}", ticket):
            raise ValueError("Invalid ticket ID")
        argv = ["planfile", "ticket", "show", ticket]
    else:
        status = next((key for key in _LISTS if operation == f"planfile.ticket.{key}"), None)
        if status is None:
            raise ValueError(invalid)
        argv = ["planfile", "ticket", "list", "--status", status]
    if result.get("argv") != argv:
        raise ValueError(invalid)
    return {
        "schema": "planfile.ask/v1",
        "operation": operation,
        "argv": argv,
        "cwd": project,
        "executed": False,
    }
