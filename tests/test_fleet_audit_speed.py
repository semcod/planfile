"""The fleet audit must stay cheap on a workspace with many stores and files."""
from __future__ import annotations

import os
from collections import Counter
from pathlib import Path

import yaml

from planfile.cli.groups.sync import fleet_audit


def write_store(project: Path) -> None:
    sprints = project / ".planfile/sprints"
    sprints.mkdir(parents=True)
    (sprints / "current.yaml").write_text(
        yaml.safe_dump({"sprint": {"tickets": {"PLF-001": {"name": "a", "status": "open"}}}}), encoding="utf-8")


def test_audit_reads_stores_with_the_fast_loader(tmp_path, monkeypatch):
    write_store(tmp_path / "org/repo")
    used = Counter()
    real = yaml.load

    def load(text, Loader):  # noqa: N803 - the name of the real parameter
        used[Loader] += 1
        return real(text, Loader=Loader)

    monkeypatch.setattr(yaml, "load", load)
    report = fleet_audit.audit_fleet_stores(tmp_path)
    assert report["stores"] == 1 and report["counts"]["active_records"] == 1
    assert set(used) == {fleet_audit.FastLoader}


def test_plain_files_are_not_examined_one_by_one(tmp_path, monkeypatch):
    write_store(tmp_path / "b")
    write_store(tmp_path / "a")
    (tmp_path / "link").symlink_to(tmp_path / "a", target_is_directory=True)
    (tmp_path / "node_modules").mkdir()
    for number in range(50):
        (tmp_path / f"file-{number}").write_text("x")
    examined = []
    real = os.stat
    monkeypatch.setattr(os, "stat", lambda path, *a, **k: examined.append(str(path)) or real(path, *a, **k))
    report = fleet_audit.audit_fleet_stores(tmp_path)
    assert not [path for path in examined if "file-" in path]
    assert report["stores"] == 2
    assert report["scope_limitations"]["symlink_directory"] == 1
    assert report["scope_limitations"]["named_directory_excluded"] >= 1
    first = fleet_audit.hashlib.sha256(b"a/.planfile").hexdigest()
    assert report["store_observations"][0]["local_locator_sha256"] == first
