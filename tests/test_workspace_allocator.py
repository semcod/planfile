from __future__ import annotations

import json
import subprocess
import threading

import pytest
from typer.testing import CliRunner

from planfile import Planfile
from planfile.cli.commands import app
from planfile.core.workspace_allocator import WorkspaceAllocator, WorkspaceAllocatorError


def _project(root, name, next_id, allocator=None):
    path = root / name
    path.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    pf = Planfile(str(path))
    config = pf.store._read_config()
    config["next_id"] = next_id
    if allocator is not None:
        config["workspace_allocator"] = str(allocator)
    pf.store._write_config(config)
    return pf


def test_without_allocator_repositories_collide(tmp_path):
    first = _project(tmp_path, "a", 100).create_ticket(name="a")
    second = _project(tmp_path, "b", 100).create_ticket(name="b")
    assert first.id == second.id == "PLF-100"


def test_shared_allocator_keeps_ids_unique_across_repositories(tmp_path):
    shared = tmp_path / "allocator.json"
    a = _project(tmp_path, "a", 100, shared)
    b = _project(tmp_path, "b", 100, shared)
    ids = [a.create_ticket(name="a1").id, b.create_ticket(name="b1").id, a.create_ticket(name="a2").id]
    assert ids == ["PLF-100", "PLF-101", "PLF-102"]
    state = json.loads(shared.read_text())
    assert state["prefixes"]["PLF"]["highwater"] == 102
    assert a.store._read_config()["next_id"] == 103


def test_local_highwater_above_shared_wins(tmp_path):
    shared = tmp_path / "allocator.json"
    WorkspaceAllocator(shared).seed("PLF", 50, project="seed")
    assert _project(tmp_path, "a", 200, shared).create_ticket(name="a").id == "PLF-200"
    assert WorkspaceAllocator(shared).highwater("PLF") == 200


def test_relative_allocator_path_resolves_from_project(tmp_path):
    pf = _project(tmp_path, "a", 7, "../shared/allocator.json")
    pf.create_ticket(name="a")
    assert json.loads((tmp_path / "shared" / "allocator.json").read_text())["prefixes"]["PLF"]["highwater"] == 7


@pytest.mark.parametrize("content", ["{", "[]", '{"schema": "other", "prefixes": {}}',
                                     '{"schema": "planfile.workspace-allocator/v1", "prefixes": {"PLF": {"highwater": -1}}}'])
def test_corrupt_state_fails_closed(tmp_path, content):
    shared = tmp_path / "allocator.json"
    shared.write_text(content)
    pf = _project(tmp_path, "a", 5, shared)
    with pytest.raises(WorkspaceAllocatorError, match="corrupt"):
        pf.create_ticket(name="a")
    assert pf.store._read_config()["next_id"] == 5
    assert shared.read_text() == content


def test_seed_never_lowers_and_requests_are_validated(tmp_path):
    shared = WorkspaceAllocator(tmp_path / "allocator.json")
    assert shared.seed("PLF", 30, project="x") == 30
    assert shared.seed("PLF", 10, project="x") == 30
    for args in [(0, 1), (1, 0), (True, 1)]:
        with pytest.raises(WorkspaceAllocatorError):
            shared.reserve("PLF", *args, project="x")


def test_lock_timeout_refuses(tmp_path):
    fcntl = pytest.importorskip("fcntl")
    shared = WorkspaceAllocator(tmp_path / "allocator.json", timeout_seconds=0.1)
    with open(shared.lock_path, "a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        with pytest.raises(WorkspaceAllocatorError, match="lock_timeout"):
            shared.reserve("PLF", 1, 1, project="x")


def test_concurrent_reservations_do_not_overlap(tmp_path):
    shared = WorkspaceAllocator(tmp_path / "allocator.json")
    results = []
    lock = threading.Lock()

    def worker():
        for _ in range(20):
            start = WorkspaceAllocator(shared.path).reserve("PLF", 1, 2, project="t")
            with lock:
                results.extend([start, start + 1])

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == list(range(1, 161))


def test_cli_check_seed_and_status(tmp_path):
    a = _project(tmp_path, "a", 10)
    b = _project(tmp_path, "b", 10)
    a.create_ticket(name="a")
    b.create_ticket(name="b")
    runner = CliRunner()
    check = runner.invoke(app, ["allocator", "check", "--project", str(tmp_path / "a"), "--project", str(tmp_path / "b")])
    assert check.exit_code == 1, check.output
    assert json.loads(check.output)["collisions"][0]["ticket"] == "PLF-010"

    shared = tmp_path / "allocator.json"
    seed = runner.invoke(app, ["allocator", "seed", "--allocator", str(shared),
                               "--project", str(tmp_path / "a"), "--project", str(tmp_path / "b")])
    assert seed.exit_code == 0, seed.output
    assert json.loads(seed.output)["highwater"] == 10
    status = runner.invoke(app, ["allocator", "status", "--allocator", str(shared), "--project", str(tmp_path / "a")])
    assert json.loads(status.output)["highwater"] == 10

    clean = runner.invoke(app, ["allocator", "check", "--project", str(tmp_path / "a")])
    assert clean.exit_code == 0 and json.loads(clean.output)["count"] == 0
