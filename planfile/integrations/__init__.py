"""Backward-compatible lazy import shim for :mod:`planfile.sync`."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from planfile.sync import (
        GenericBackend,
        GitHubBackend,
        GitHubProjectsBackend,
        GitHubProjectsError,
        GitLabBackend,
        JiraBackend,
        MockBackend,
        OneDevBackend,
        OneDevError,
        PMBackend,
        TicketRef,
        TicketState,
    )

__all__ = [
    "TicketRef",
    "TicketState",
    "PMBackend",
    "GenericBackend",
    "GitHubBackend",
    "GitHubProjectsBackend",
    "GitHubProjectsError",
    "MockBackend",
    "JiraBackend",
    "GitLabBackend",
    "OneDevBackend",
    "OneDevError",
]


def __getattr__(name: str) -> Any:
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module("planfile.sync"), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
