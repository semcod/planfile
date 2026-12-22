"""Sync with external PM systems (renamed from integrations/).

Canonical location for all PM backend integrations. Backend modules are loaded
lazily on attribute access so local commands such as ``planfile ticket list`` do
not pay the startup cost of ``requests`` or ``PyGithub`` when reading config.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from planfile.sync.base import PMBackend, TicketRef, TicketState
    from planfile.sync.generic import GenericBackend
    from planfile.sync.github import GitHubBackend
    from planfile.sync.github_projects import GitHubProjectsBackend, GitHubProjectsError
    from planfile.sync.gitlab import GitLabBackend
    from planfile.sync.jira import JiraBackend
    from planfile.sync.mock import MockBackend
    from planfile.sync.onedev import OneDevBackend, OneDevError

_EXPORTS: dict[str, str] = {
    "TicketRef": "planfile.sync.base",
    "TicketState": "planfile.sync.base",
    "PMBackend": "planfile.sync.base",
    "GenericBackend": "planfile.sync.generic",
    "GitHubBackend": "planfile.sync.github",
    "GitHubProjectsBackend": "planfile.sync.github_projects",
    "GitHubProjectsError": "planfile.sync.github_projects",
    "MockBackend": "planfile.sync.mock",
    "JiraBackend": "planfile.sync.jira",
    "GitLabBackend": "planfile.sync.gitlab",
    "OneDevBackend": "planfile.sync.onedev",
    "OneDevError": "planfile.sync.onedev",
}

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
    mod_name = _EXPORTS.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(mod_name), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
