"""Shared GitHub token resolution for sync backends and CLI commands."""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Callable
from typing import Literal, overload

MISSING_GITHUB_AUTH_MESSAGE = (
    "GitHub token not found. Configure a token via integration config (token=), "
    "set GITHUB_TOKEN or GH_TOKEN in the environment, or authenticate the GitHub CLI "
    "with `gh auth login`."
)

_GH_CLI_TIMEOUT_SECONDS = 5
# `gh auth token` is cached per process, but only for a bounded time: planfile also
# runs inside long-lived services (daemons, the API, watchers). A token cached
# forever survives `gh auth refresh`/`gh auth login`, and a cached failure (gh still
# locked at boot, a 5 s timeout under load) would disable GitHub sync until restart.
_GH_CLI_SUCCESS_TTL_SECONDS = 600.0
_GH_CLI_FAILURE_TTL_SECONDS = 60.0
# (token or None, monotonic expiry); None = nothing cached.
_gh_cli_token_cache: tuple[str | None, float] | None = None


def _normalize_token(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or "${" in cleaned:
        return None
    return cleaned


def clear_github_token_cache() -> None:
    """Reset the in-process `gh auth token` cache (primarily for tests)."""
    global _gh_cli_token_cache
    _gh_cli_token_cache = None


def _resolve_from_gh_cli() -> str | None:
    global _gh_cli_token_cache
    now = time.monotonic()
    if _gh_cli_token_cache is not None and now < _gh_cli_token_cache[1]:
        return _gh_cli_token_cache[0]

    resolved: str | None = None
    try:
        completed = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            timeout=_GH_CLI_TIMEOUT_SECONDS,
            check=False,
        )
        if completed.returncode == 0:
            resolved = _normalize_token(completed.stdout)
    except (OSError, subprocess.SubprocessError):
        resolved = None

    ttl = _GH_CLI_SUCCESS_TTL_SECONDS if resolved is not None else _GH_CLI_FAILURE_TTL_SECONDS
    _gh_cli_token_cache = (resolved, now + ttl)
    return resolved


@overload
def resolve_github_token(
    explicit_token: str | None = None,
    *,
    env_lookup: Callable[[str], str | None] | None = None,
    required: Literal[True],
) -> str: ...


@overload
def resolve_github_token(
    explicit_token: str | None = None,
    *,
    env_lookup: Callable[[str], str | None] | None = None,
    required: Literal[False] = False,
) -> str | None: ...


def resolve_github_token(
    explicit_token: str | None = None,
    *,
    env_lookup: Callable[[str], str | None] | None = None,
    required: bool = False,
) -> str | None:
    """Resolve a GitHub token from config, GITHUB_TOKEN, GH_TOKEN, or `gh auth token`.

    Resolution order:
    1. Explicit ``explicit_token`` from integration config or constructor argument.
    2. ``GITHUB_TOKEN`` environment variable (or ``env_lookup`` callback).
    3. ``GH_TOKEN`` environment variable (or ``env_lookup`` callback).
    4. ``gh auth token`` subprocess (short timeout, no shell, cached in-process).
    """
    token = _normalize_token(explicit_token)
    if token is not None:
        return token

    lookup = env_lookup or os.environ.get
    for env_name in ("GITHUB_TOKEN", "GH_TOKEN"):
        token = _normalize_token(lookup(env_name))
        if token is not None:
            return token

    token = _resolve_from_gh_cli()
    if token is not None:
        return token

    if required:
        raise ValueError(MISSING_GITHUB_AUTH_MESSAGE)
    return None
