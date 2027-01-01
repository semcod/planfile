"""Identify workspace projections without treating a marker as write authority."""

from __future__ import annotations

import re
from typing import Literal

_TITLE = re.compile(r"\[PLF-[0-9]+\] Workspace task · (?:critical|high|normal|low)")
_MARKER = re.compile(
    r"<!-- planfile:deduplication-key=([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+):"
    r"([a-f0-9]{16}):(PLF-[0-9]+) -->"
)
_SUMMARY = re.compile(r"Planfile `(PLF-[0-9]+)` · `([a-z_]+)` · `(critical|high|normal|low)`")
_NOTICE = "Tracking only. Details remain in the originating workspace."


def tracking_kind(
    repository: str | None,
    title: object,
    body: object,
) -> Literal["workspace", "ambiguous"] | None:
    """Reserve intact and damaged projections. Ordinary cross-store markers are valid."""
    if not isinstance(body, str):
        return None
    text = body.replace("\r\n", "\n").strip()
    first, _, rest = text.partition("\n")
    marked = first.startswith("<!-- planfile:deduplication-key=")
    summary = rest if marked else text
    named = isinstance(title, str) and _TITLE.fullmatch(title) is not None
    # A title, a quote in prose or a marker on its own is insufficient.
    if not (
        named
        and (marked or summary.startswith("Planfile `") or _NOTICE in text)
        or marked
        and summary.startswith("Planfile `")
        and _NOTICE in summary
    ):
        return None

    marker = _MARKER.fullmatch(first)
    header = _SUMMARY.fullmatch(summary.partition("\n")[0])
    if not marker or not header or not isinstance(repository, str):
        return "ambiguous"
    repo, _, ticket = marker.groups()
    reference, status, priority = header.groups()
    if repo.lower() != repository.lower() or ticket != reference:
        return "ambiguous"

    # Use the actual formatter rather than accepting a matching marker from
    # another store, an appended description or an edited human follow-up.
    from planfile.sync.workspace import ACTIVE, TERMINAL, projection

    if status not in ACTIVE | TERMINAL:
        return "ambiguous"
    expected = projection(ticket, {"status": status, "priority": priority}, first)
    if expected["body"] == text and expected["title"] == title:
        return "workspace"
    return "ambiguous"


def protected_ticket(repository: str | None, ticket: dict) -> bool:
    """A managed description may have lost the outer marker during extraction."""
    metadata = ticket.get("metadata")
    if isinstance(metadata, dict) and metadata.get("workspace_tracking") in (
        "workspace",
        "ambiguous",
    ):
        return True
    return (
        tracking_kind(
            repository,
            ticket.get("name") or ticket.get("title"),
            ticket.get("description") or ticket.get("body"),
        )
        is not None
    )
