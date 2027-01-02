#!/usr/bin/env python3
"""Report installed Planfile versions and install the ``planfile`` command of a host.

Run from any directory; only the standard library is needed::

    python -m planfile.host_cli report --expect 0.1.142 --python /usr/bin/python3 --command ~/.local/bin/planfile
    python -m planfile.host_cli install --version 0.1.142 --root DIR --link ~/.local/bin/planfile --workspace ~/github
    python -m planfile.host_cli rollback --root DIR

``report`` only reads. ``install`` and ``rollback`` show a plan and change nothing without
``--apply``. An installation is a new virtual environment under ``--root``; older ones stay there,
so a rollback only restores the link. Inside ``--workspace`` the command runs isolated from the
current directory and without auto-update.

States: ``current``, ``stale_label`` (the expected code runs, the package metadata names another
version), ``stale_code`` and ``unknown`` (a version could not be read; never counted as current).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

SCHEMA = "planfile.host-cli/v1"
STATE_NAME = "host-cli.json"
VERSION = re.compile(r"\d+\.\d+\.\d+(?:[-+.][0-9A-Za-z.]+)?")
PROBE = """
import json
out = {}
try:
    import importlib.metadata as metadata
    out["metadata_version"] = metadata.version("planfile")
except Exception:
    pass
try:
    import planfile
    out["code_version"] = getattr(planfile, "__version__", None)
    out["path"] = planfile.__file__
except Exception as error:
    out["error"] = type(error).__name__
print(json.dumps(out))
"""
LAUNCHER = """#!/bin/sh
# Written by planfile.host_cli. Restore the earlier command with its rollback action.
set -eu
here=$(pwd -P)
case "$here/" in
  {workspace}/*) export NO_AUTOUPDATE=1; exec {python} -I -B -c {entry} "$@" ;;
  *) exec {python} -I -c {entry} "$@" ;;
esac
"""
ENTRY = "import sys; from planfile.cli.commands import main; sys.argv[0] = 'planfile'; sys.exit(main())"


class HostCliError(RuntimeError):
    """A condition that stops the action before it changes the command."""


def _run(command: list[str], timeout: int = 60, cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    # The current directory must not supply the package that is being examined.
    environment = {key: value for key, value in os.environ.items() if key not in {"PYTHONPATH", "PYTHONHOME"}}
    with tempfile.TemporaryDirectory(prefix="planfile-host-cli-") as neutral:
        return subprocess.run(command, cwd=cwd or neutral, env=environment, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, errors="replace", timeout=timeout)


def classify(code: str | None, label: str | None, expected: str) -> str:
    """Name the state of one installation; a missing version is never taken as a match."""
    if not code:
        return "unknown"
    if code != expected:
        return "stale_code"
    if label is None:
        return "unknown"
    return "current" if label == expected else "stale_label"


def probe_python(python: str, expected: str) -> dict[str, Any]:
    row: dict[str, Any] = {"kind": "python", "target": python, "metadata_version": None, "code_version": None}
    try:
        done = _run([python, "-I", "-c", PROBE])
        row.update(json.loads(done.stdout.strip().splitlines()[-1]))
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError) as error:
        row["error"] = type(error).__name__
    row["state"] = classify(row["code_version"], row["metadata_version"], expected)
    return row


def probe_command(command: str, expected: str, directory: str | None = None) -> dict[str, Any]:
    """Ask a command for its version, as its callers see it in ``directory``."""
    row: dict[str, Any] = {"kind": "command", "target": command, "directory": directory,
                           "resolved": os.path.realpath(command), "code_version": None, "intake_report": None}
    try:
        done = _run([command, "--version"], cwd=directory)
        found = VERSION.search(done.stdout) if done.returncode == 0 else None
        row["code_version"] = found.group(0) if found else None
        row["intake_report"] = _run([command, "ticket", "intake-report", "--help"], cwd=directory).returncode == 0
    except (OSError, subprocess.TimeoutExpired) as error:
        row["error"] = type(error).__name__
    # A command reports only the code that runs, so there is no label to compare.
    row["state"] = classify(row["code_version"], row["code_version"], expected)
    return row


def report(expected: str, pythons: list[str], commands: list[str], workspace: str | None) -> dict[str, Any]:
    rows = [probe_python(item, expected) for item in pythons]
    for item in commands:
        rows.append(probe_command(item, expected))
        if workspace:
            rows.append(probe_command(item, expected, workspace))
    return {"schema": SCHEMA, "expected": expected, "consistent": bool(rows) and all(
        row["state"] == "current" for row in rows), "installations": rows}


def _switch(link: Path, target: str) -> None:
    """Replace the link in one step, so that a caller always finds a command."""
    temporary = link.with_name(f".{link.name}.{os.getpid()}")
    os.symlink(target, temporary)
    try:
        os.replace(temporary, link)
    except OSError:
        temporary.unlink()
        raise


def _write_state(root: Path, state: dict[str, Any]) -> None:
    temporary = root / f".{STATE_NAME}.{os.getpid()}"
    temporary.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, root / STATE_NAME)


def _build(version: str, release: Path, launcher: Path, workspace: Path, wheelhouse: Path | None) -> None:
    """Create the environment of one release together with its launcher."""
    python = release / "bin" / "python"
    source = ["--no-index", "--find-links", str(wheelhouse.resolve())] if wheelhouse else []
    for command in ([sys.executable, "-I", "-m", "venv", str(release)],
                    [str(python), "-I", "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                     "--only-binary=:all:", "--quiet", *source, f"planfile=={version}"]):
        if _run(command, timeout=900).returncode:
            raise HostCliError("installation_failed")
    quoted = shlex.quote
    launcher.write_text(LAUNCHER.format(workspace=quoted(str(workspace)), python=quoted(str(python)),
                                        entry=quoted(ENTRY)), encoding="utf-8")
    launcher.chmod(0o755)


def install(version: str, root: Path, link: Path, workspace: Path, *, apply: bool,
            wheelhouse: Path | None = None) -> dict[str, Any]:
    if not VERSION.fullmatch(version):
        raise HostCliError("invalid_version")
    root, workspace = root.resolve(), workspace.resolve()
    link = link.parent.resolve() / link.name
    release = root / f"planfile-{version}"
    python, launcher = release / "bin" / "python", release / "planfile-host"
    previous = os.readlink(link) if link.is_symlink() else None
    plan = {"schema": SCHEMA, "action": "install", "applied": False, "version": version,
            "environment": str(release), "link": str(link), "previous": previous, "target": str(launcher)}
    if previous is None and os.path.lexists(link):
        raise HostCliError("link_is_a_regular_file")
    if previous == str(launcher):
        return {**plan, "unchanged": True}
    reused = launcher.is_file()
    if release.exists() and not reused:
        raise HostCliError("environment_incomplete")
    if not apply:
        return plan
    root.mkdir(parents=True, exist_ok=True)
    try:
        if not reused:
            _build(version, release, launcher, workspace, wheelhouse)
        checks = [probe_python(str(python), version), probe_command(str(launcher), version),
                  probe_command(str(launcher), version, str(workspace))]
        if any(row["state"] != "current" or row.get("intake_report") is False for row in checks):
            raise HostCliError("installed_version_not_verified")
    except BaseException:
        if not reused:
            shutil.rmtree(release, ignore_errors=True)
        raise
    link.parent.mkdir(parents=True, exist_ok=True)
    # The way back is recorded before the command changes.
    _write_state(root, {"schema": SCHEMA, "version": version, "link": str(link), "previous": previous,
                        "target": str(launcher)})
    _switch(link, str(launcher))
    return {**plan, "applied": True, "checks": checks}


def rollback(root: Path, *, apply: bool) -> dict[str, Any]:
    try:
        state = json.loads((root / STATE_NAME).read_text(encoding="utf-8"))
        link, previous, target = Path(state["link"]), state["previous"], state["target"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise HostCliError("no_recorded_installation") from error
    current = os.readlink(link) if link.is_symlink() else None
    plan = {"schema": SCHEMA, "action": "rollback", "applied": False, "link": str(link), "target": previous}
    if current == previous:
        return {**plan, "unchanged": True}
    if current != target:
        raise HostCliError("link_changed_since_installation")
    if previous is not None and not (link.parent / previous).exists():
        raise HostCliError("previous_command_missing")
    if apply:
        if previous is None:
            link.unlink()
        else:
            _switch(link, previous)
    return {**plan, "applied": apply}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m planfile.host_cli", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest="action", required=True)
    item = actions.add_parser("report", help="read the versions of the given installations")
    item.add_argument("--expect", required=True, metavar="VERSION")
    item.add_argument("--python", action="append", default=[], metavar="PATH")
    item.add_argument("--command", action="append", default=[], metavar="PATH")
    item.add_argument("--workspace", metavar="DIR", help="also run each command inside this directory")
    item = actions.add_parser("install", help="install a release and point the command at it")
    item.add_argument("--version", required=True)
    item.add_argument("--root", type=Path, required=True)
    item.add_argument("--link", type=Path, required=True)
    item.add_argument("--workspace", type=Path, required=True)
    item.add_argument("--wheelhouse", type=Path, help="install from this directory instead of the package index")
    item.add_argument("--apply", action="store_true")
    item = actions.add_parser("rollback", help="restore the earlier command")
    item.add_argument("--root", type=Path, required=True)
    item.add_argument("--apply", action="store_true")
    options = parser.parse_args(argv)
    try:
        if options.action == "report":
            if not options.python and not options.command:
                parser.error("report needs --python or --command")
            result = report(options.expect, options.python, options.command, options.workspace)
        elif options.action == "install":
            result = install(options.version, options.root.expanduser(), options.link.expanduser(),
                             options.workspace.expanduser(), apply=options.apply, wheelhouse=options.wheelhouse)
        else:
            result = rollback(options.root.expanduser(), apply=options.apply)
    except HostCliError as error:
        print(json.dumps({"schema": SCHEMA, "action": options.action, "error": str(error)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result.get("consistent", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
