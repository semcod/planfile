"""Installed Planfile versions and the host command, on temporary directories only."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from planfile import host_cli

COMMANDS = '''
import os, sys
def main():
    if sys.argv[1:] == ["--version"]:
        print("Planfile CLI version: {version}")
    elif sys.argv[1:3] == ["ticket", "intake-report"]:
        return {intake}
    else:
        print(os.environ.get("NO_AUTOUPDATE", "-"), sys.flags.isolated, *sys.argv[1:])
    return 0
'''


def make_wheel(folder: Path, version: str, *, code: str | None = None, intake: int = 0) -> None:
    folder.mkdir(exist_ok=True)
    info = f"planfile-{version}.dist-info"
    files = {
        "planfile/__init__.py": f'__version__ = "{code or version}"\n',
        "planfile/cli/__init__.py": "",
        "planfile/cli/commands.py": COMMANDS.format(version=code or version, intake=intake),
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: planfile\nVersion: {version}\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    with zipfile.ZipFile(folder / f"planfile-{version}-py3-none-any.whl", "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
        archive.writestr(f"{info}/RECORD", "".join(f"{name},,\n" for name in [*files, f"{info}/RECORD"]))


@pytest.fixture
def host(tmp_path):
    old = tmp_path / "old-planfile"
    old.write_text("#!/bin/sh\necho 'Planfile CLI version: 0.1.140'\n[ \"$1\" != ticket ]\n")
    old.chmod(0o755)
    workspace = tmp_path / "work space"
    (workspace / "planfile").mkdir(parents=True)
    (workspace / "planfile" / "__init__.py").write_text("raise SystemExit('shadowed')\n")
    (tmp_path / "bin").mkdir()
    link = tmp_path / "bin" / "planfile"
    link.symlink_to(old)
    return {"old": old, "workspace": workspace, "link": link, "root": tmp_path / "releases",
            "wheels": tmp_path / "wheels"}


def install(host, version="0.1.142", apply=True):
    return host_cli.install(version, host["root"], host["link"], host["workspace"], apply=apply,
                            wheelhouse=host["wheels"])


@pytest.mark.parametrize("code,label,state", [
    ("0.1.142", "0.1.142", "current"), ("0.1.142", "0.1.132", "stale_label"),
    ("0.1.132", "0.1.132", "stale_code"), ("0.1.132", "0.1.142", "stale_code"),
    (None, "0.1.142", "unknown"), ("0.1.142", None, "unknown"), (None, None, "unknown"),
])
def test_classification(code, label, state):
    assert host_cli.classify(code, label, "0.1.142") == state


def test_report_reads_commands_and_keeps_unknown_apart(host, tmp_path, capsys):
    missing = str(tmp_path / "missing")
    assert host_cli.main(["report", "--expect", "0.1.142", "--command", str(host["link"]), "--command", missing,
                          "--python", missing]) == 1
    rows = json.loads(capsys.readouterr().out)["installations"]
    assert [row["state"] for row in rows] == ["unknown", "stale_code", "unknown"]
    assert rows[1]["code_version"] == "0.1.140" and rows[1]["intake_report"] is False


def test_report_ignores_a_package_in_the_current_directory(host, monkeypatch):
    monkeypatch.chdir(host["workspace"])
    row = host_cli.probe_python(sys.executable, "0.1.142")
    assert row.get("path") != str(host["workspace"] / "planfile" / "__init__.py")


def test_preview_changes_nothing(host):
    result = install(host, apply=False)
    assert result["applied"] is False
    assert not host["root"].exists() and os.readlink(host["link"]) == str(host["old"])


def test_install_and_rollback(host):
    make_wheel(host["wheels"], "0.1.142")
    assert install(host)["applied"] is True
    link = str(host["link"])
    assert host_cli.report("0.1.142", [], [link], str(host["workspace"]))["consistent"] is True

    def call(directory):
        environment = {key: value for key, value in os.environ.items() if key != "NO_AUTOUPDATE"}
        return subprocess.run([link, "a b"], cwd=directory, env=environment, capture_output=True,
                              text=True, check=True).stdout.strip()

    inside = host["workspace"] / "sub"
    inside.mkdir()
    sibling = host["workspace"].with_name("work space-other")
    sibling.mkdir()
    assert call(host["workspace"]) == call(inside) == "1 1 a b"
    assert call(sibling) == "- 1 a b"
    assert install(host)["unchanged"] is True

    assert host_cli.rollback(host["root"], apply=False)["applied"] is False
    assert os.readlink(link) != str(host["old"])
    assert host_cli.rollback(host["root"], apply=True)["applied"] is True
    assert os.readlink(link) == str(host["old"])
    assert host_cli.rollback(host["root"], apply=True)["unchanged"] is True
    assert install(host)["applied"] is True  # the release is still there and is verified again


@pytest.mark.parametrize("wheel", [{"code": "0.1.141"}, {"intake": 2}, None])
def test_a_failed_installation_keeps_the_command(host, wheel):
    host["wheels"].mkdir()
    if wheel is not None:
        make_wheel(host["wheels"], "0.1.142", **wheel)
    with pytest.raises(host_cli.HostCliError):
        install(host)
    assert os.readlink(host["link"]) == str(host["old"])
    assert list(host["root"].iterdir()) == []  # nothing blocks the next attempt


def test_rollback_refuses_a_link_that_someone_else_changed(host, tmp_path):
    host["root"].mkdir()
    (host["root"] / host_cli.STATE_NAME).write_text(json.dumps(
        {"link": str(host["link"]), "previous": "/elsewhere", "target": str(tmp_path / "new")}))
    with pytest.raises(host_cli.HostCliError, match="link_changed"):
        host_cli.rollback(host["root"], apply=True)
    assert os.readlink(host["link"]) == str(host["old"])


def test_a_regular_file_is_not_replaced(host):
    host["link"].unlink()
    host["link"].write_text("mine")
    with pytest.raises(host_cli.HostCliError, match="regular_file"):
        install(host)
    assert host["link"].read_text() == "mine"
