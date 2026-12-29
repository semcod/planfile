# SPDX-License-Identifier: Apache-2.0
"""Read-only CLI command for three-way TicketProposalV1 reconciliation."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import typer

from planfile.proposal_reconcile import (
    UNKNOWN_REVISION,
    compare_snapshots,
    create_return_package,
    read_local_proposal_bindings,
)


def _read_git_head(project_dir: Path) -> str:
    if not project_dir.exists():
        return UNKNOWN_REVISION
    try:
        out = subprocess.check_output(
            ["git", "-C", str(project_dir), "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
        head = out.decode("utf-8", errors="replace").strip()
        return head if len(head) == 40 else UNKNOWN_REVISION
    except (OSError, subprocess.SubprocessError):
        return UNKNOWN_REVISION


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def proposal_reconcile_cmd(
    incoming: Path = typer.Option(
        ...,
        "--incoming",
        help="Incoming snapshot JSON (snapshot mode) or TicketProposalV1 JSON list (--project mode).",
    ),
    base: Path | None = typer.Option(
        None,
        "--base",
        help="Base snapshot JSON (mutually exclusive with --project).",
    ),
    local: Path | None = typer.Option(
        None,
        "--local",
        help="Local snapshot JSON (mutually exclusive with --project).",
    ),
    project: Path | None = typer.Option(
        None,
        "--project",
        help="Read-only local repository path with .planfile store.",
    ),
    scope: str | None = typer.Option(
        None,
        "--scope",
        help="Canonical scope URI (required with --project, e.g. scope://github.com/org/repo).",
    ),
    revision: str | None = typer.Option(
        None,
        "--revision",
        help="Optional 40-hex commit SHA or UNKNOWN (defaults to read-only git rev-parse HEAD).",
    ),
    jsonl: bool = typer.Option(
        False,
        "--jsonl",
        help="Emit one advisory decision JSON object per line.",
    ),
    return_package: Path | None = typer.Option(
        None,
        "--return-package",
        help="Write a new read-only return ZIP without overwriting existing files.",
    ),
    approved_fixture_source: Path | None = typer.Option(
        None,
        "--approved-fixture-source",
        help="Optional reviewed synthetic fixture source JSON for unified source diffs.",
    ),
) -> None:
    """Compare BASE, LOCAL, and INCOMING TicketProposalV1 snapshots (strictly read-only)."""
    try:
        if project is not None:
            if base is not None or local is not None:
                raise ValueError("--project is mutually exclusive with --base and --local")
            if not scope:
                raise ValueError("--scope is required with --project")
            raw_incoming = _load_json(incoming)
            if not isinstance(raw_incoming, list):
                raise ValueError("--incoming must be a JSON list of TicketProposalV1 objects with --project")
            resolved_rev = revision if revision is not None else _read_git_head(project)
            readback = read_local_proposal_bindings(
                project,
                raw_incoming,
                scope=scope,
                revision=resolved_rev,
            )
            base_snap = readback["base"]
            local_snap = readback["local"]
            incoming_snap = readback["incoming"]
        else:
            if base is None or local is None:
                raise ValueError("Provide both --base and --local, or use --project with --scope")
            base_snap = _load_json(base)
            local_snap = _load_json(local)
            incoming_snap = _load_json(incoming)

        if return_package is not None:
            approved = _load_json(approved_fixture_source) if approved_fixture_source else None
            manifest = create_return_package(
                base_snap,
                local_snap,
                incoming_snap,
                return_package,
                approved=approved,
            )
            typer.echo(json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False))
            return

        report = compare_snapshots(base_snap, local_snap, incoming_snap)
        if jsonl:
            for decision in report["decisions"]:
                typer.echo(json.dumps(decision, sort_keys=True, ensure_ascii=False))
        else:
            typer.echo(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False))
    except (OSError, ValueError, FileExistsError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
