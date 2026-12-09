"""Delivery-plan CLI commands.

These commands are thin projections of the delivery-plan contract that already
lives in :mod:`planfile.delivery_plan_contracts` and
:mod:`planfile.delivery_plan`. They add no planning semantics of their own:

* ``preflight`` classifies and validates a payload without touching storage and
  never initializes a Planfile store.
* ``materialize`` is a dry-run unless ``--apply`` is passed; the dry-run only
  evaluates the same preflight report.
* ``show`` reads a persisted delivery plan and never writes one.

Machine-readable JSON always goes to plain stdout so automation can parse it
(see ``tests/test_cli_json_output.py``).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import typer

from planfile.cli.core import console
from planfile.delivery_plan import DeliveryPlanError
from planfile.delivery_plan_contracts import preflight_delivery_plan_payload

_OUTPUT_FORMATS = {"json", "text"}
_TEXT_KEYS = (
    "ok",
    "kind",
    "schema",
    "code",
    "plan_id",
    "repository",
    "candidate_count",
    "materialize_allowed",
    "bundle_id",
    "subplan_count",
    "dry_run",
    "applied",
    "detail",
)


def _emit(payload: dict[str, Any], output_format: str) -> None:
    """Write one result document in the requested format."""

    if output_format not in _OUTPUT_FORMATS:
        raise typer.BadParameter("format must be json or text", param_hint="--format")
    if output_format == "json":
        sys.stdout.write(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        )
        return
    for key in _TEXT_KEYS:
        if key in payload:
            console.print(f"{key}: {payload[key]}")
    for error in payload.get("errors") or []:
        if isinstance(error, dict):
            console.print(
                f"  - {error.get('field_path', '')}: {error.get('message', '')}".rstrip()
            )


def _read_json_document(path: Path) -> Any:
    """Read one JSON document, reporting unusable input as a command error."""

    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise typer.BadParameter(f"no such file: {path}", param_hint="PAYLOAD") from exc
    except OSError as exc:
        raise typer.BadParameter(
            f"cannot read {path}: {exc.strerror}", param_hint="PAYLOAD"
        ) from exc
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(
            f"{path} is not valid JSON: {exc.msg} (line {exc.lineno})", param_hint="PAYLOAD"
        ) from exc


def _read_receipts(path: Path | None) -> list[dict[str, Any]]:
    """Read an optional terminal-receipt list without inventing receipts."""

    if path is None:
        return []
    value = _read_json_document(path)
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise typer.BadParameter(
            f"{path} must contain a JSON list of terminal receipt objects",
            param_hint="--receipts",
        )
    return value


def _store_ready(target: Path) -> bool:
    """Return whether the target already owns a Planfile store."""

    return (target / ".planfile").is_dir()


def create_delivery_app() -> typer.Typer:
    """Create and return the delivery-plan sub-app."""

    app = typer.Typer(help="Validate and materialize delivery plans")

    @app.command("preflight")
    def delivery_preflight(
        payload: Path = typer.Argument(
            ...,
            metavar="PAYLOAD",
            help="Compiled work plan, delivery bundle or import envelope (JSON)",
        ),
        output_format: str = typer.Option(
            "json", "--format", help="Output format: json or text"
        ),
    ) -> None:
        """Validate a delivery payload without touching storage."""

        report = preflight_delivery_plan_payload(_read_json_document(payload))
        _emit(report, output_format)
        if not report.get("ok"):
            raise typer.Exit(1)

    @app.command("materialize")
    def delivery_materialize(
        payload: Path = typer.Argument(
            ..., metavar="PAYLOAD", help="Native compiled work plan (JSON)"
        ),
        apply: bool = typer.Option(
            False, "--apply", help="Create or recover tickets; default is a dry-run"
        ),
        target: Path = typer.Option(
            Path("."), "--target", "-t", help="Planfile project root"
        ),
        receipts: Path | None = typer.Option(
            None, "--receipts", help="JSON list of terminal receipts"
        ),
        output_format: str = typer.Option(
            "json", "--format", help="Output format: json or text"
        ),
    ) -> None:
        """Materialize a compiled plan, or preview it with the default dry-run."""

        document = _read_json_document(payload)
        report = preflight_delivery_plan_payload(document)
        if not report.get("ok"):
            _emit({**report, "dry_run": not apply, "applied": False}, output_format)
            raise typer.Exit(1)
        if not apply:
            _emit({**report, "dry_run": True, "applied": False}, output_format)
            return
        if not isinstance(document, dict):
            raise typer.BadParameter("payload must be a JSON object", param_hint="PAYLOAD")
        if not _store_ready(target):
            _emit(
                {
                    "ok": False,
                    "dry_run": False,
                    "applied": False,
                    "code": "delivery_plan_store_missing",
                    "detail": f"{target} has no .planfile store",
                },
                output_format,
            )
            raise typer.Exit(1)

        # Import lazily: ``Planfile`` initializes a store on construction, which
        # must not happen for the dry-run or preflight paths above.
        from planfile import Planfile

        backend = Planfile(str(target))
        try:
            state = backend.materialize_delivery_plan(
                document, terminal_receipts=_read_receipts(receipts)
            )
        except DeliveryPlanError as exc:
            _emit(
                {
                    "ok": False,
                    "dry_run": False,
                    "applied": False,
                    "code": str(exc),
                },
                output_format,
            )
            raise typer.Exit(1) from exc
        _emit(
            {"ok": True, "dry_run": False, "applied": True, "state": state}, output_format
        )

    @app.command("show")
    def delivery_show(
        plan_id: str = typer.Argument(..., help="Delivery plan id"),
        target: Path = typer.Option(
            Path("."), "--target", "-t", help="Planfile project root"
        ),
        output_format: str = typer.Option(
            "json", "--format", help="Output format: json or text"
        ),
    ) -> None:
        """Show the persisted durable state of one delivery plan."""

        if not _store_ready(target):
            _emit(
                {
                    "ok": False,
                    "code": "delivery_plan_store_missing",
                    "detail": f"{target} has no .planfile store",
                },
                output_format,
            )
            raise typer.Exit(1)

        from planfile import Planfile

        backend = Planfile(str(target))
        try:
            state = backend.delivery_plans.get(plan_id)
        except DeliveryPlanError as exc:
            _emit({"ok": False, "code": str(exc), "plan_id": plan_id}, output_format)
            raise typer.Exit(1) from exc
        if state is None:
            _emit(
                {"ok": False, "code": "delivery_plan_state_missing", "plan_id": plan_id},
                output_format,
            )
            raise typer.Exit(1)
        _emit({"ok": True, "plan_id": plan_id, "state": state}, output_format)

    return app
