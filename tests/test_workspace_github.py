"""Offline workspace tests. The optional sibling policy is exercised when installed."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import typer
from typer.testing import CliRunner

from planfile.cli.groups.ticket import register_ticket_commands
from planfile.core.store import Store, Ticket
from planfile.sync.state import SyncState
from planfile.sync.workspace import Journal, Workspace, binding, excluded, link, projection, route
from planfile.sync.workspace_github import Mismatch, view

REPO = "example/private"
PUBLIC = "example/library"


class Transport:
    valid = {REPO, PUBLIC}
    incoming = ()

    def __init__(self):
        self.items = {}
        self.calls = []
        self.lost = False

    def snapshot(self, requests):
        return {key: view(x) for key, x in self.items.items() if key[1] in requests[key[0]]}

    def find(self, repo, marker):
        return next(
            (view(x) for (r, _n), x in self.items.items() if r == repo and marker in x["body"]),
            None,
        )

    def create(self, repo, payload):
        self.calls.append("create")
        n = len(self.items) + 1
        self.items[repo, n] = {
            "url": link(repo, n)["url"],
            "number": n,
            "id": str(n),
            "state": "open",
            **payload,
        }
        if self.lost:
            raise TimeoutError
        return view(self.items[repo, n])

    def patch(self, repo, old, changes):
        item = self.items[repo, old["number"]]
        assert view(item) == old
        self.calls.append("patch")
        if "stateReason" in changes:
            item.update(state="closed", stateReason=changes["stateReason"])
        else:
            item.update(changes)
        return view(item)

    def read(self, repo, n):
        return self.items[repo, n]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store = Store(tmp_path)
    (store.base_dir / "sync").mkdir(parents=True, exist_ok=True)
    (store.base_dir / "sync/workspace.json").write_text("{}")
    cfg = {
        "schema": "planfile.workspace-github/v1",
        "fallback": REPO,
        "store": SyncState(store.base_dir, "github", repository=REPO).store_identity,
        "repositories": {REPO: {"id": 1, "private": True}, PUBLIC: {"id": 2, "private": False}},
    }
    return store, cfg, Transport(), Journal(tmp_path / "journal.sqlite3")


def run(env, actions=None, apply=True):
    if actions is None:
        policy = pytest.importorskip("urireactor.planfile_sync")
    else:
        policy = SimpleNamespace(Observation=SimpleNamespace, decide=Mock(side_effect=actions))
    return Workspace(*env, policy, apply=apply).run()


def create(store, **data):
    return store.create_ticket(
        Ticket(id=store.next_id(), name="private title", description="private text", **data)
    )


def test_metadata_only_and_explicit_route(env):
    store, config, provider, journal = env
    ticket = create(store, labels=["repo:" + PUBLIC])
    assert not run(env, ["create"])["alerts"]
    assert binding(store.get_ticket(ticket.id)) == (PUBLIC, 1)
    item = provider.items[PUBLIC, 1]
    assert "private" not in str(item)
    assert journal.read()[ticket.id]["managed"]
    assert not run(env, ["observe"])["alerts"]
    assert provider.calls == ["create"]
    assert route({}, config) == (REPO, None)
    with pytest.raises(Mismatch):
        route({"labels": ["repo:" + PUBLIC, "repo:" + REPO]}, config)
    with pytest.raises(Mismatch):
        route({"sync": {"github": {"id": "3"}}}, config)
    with pytest.raises(Mismatch):
        projection("PLF-99", {"status": "open", "priority": "private text"}, "test")
    config["repositories"][REPO]["private"] = False
    with pytest.raises(Mismatch):
        run(env, [])


def test_cli_opt_out_survives_reload(env):
    store, _, provider, _ = env
    app = typer.Typer()
    register_ticket_commands(app)

    def cli(*args):
        result = CliRunner().invoke(app, ["ticket", *args])
        assert result.exit_code == 0, (result.stdout, result.exception)

    cli("create", "deliberate local", "--no-sync")
    assert excluded(Store(store.project_dir).get_ticket("PLF-001").model_dump())
    cli("create", "ordinary")
    cli("update", "PLF-002", "--note", "hidden", "--no-sync")
    assert run(env, [])["counts"] == {"opt_out": 2}
    cli("update", "PLF-002", "--name", "edited", "--sync")
    assert not excluded(Store(store.project_dir).get_ticket("PLF-002").model_dump())
    cli("done", "PLF-002", "--no-sync")
    assert excluded(Store(store.project_dir).get_ticket("PLF-002").model_dump())
    assert not provider.calls


def test_recover_lost_create_once(env, monkeypatch):
    store, cfg, provider, journal = env
    t = create(store)
    provider.lost = True
    assert run(env, ["create"])["alerts"][t.id] == "TimeoutError"
    assert journal.read()[t.id]["pending"]
    job = journal.read()[t.id]
    journal.save(t.id, {**job, "due": 0})
    restarted = (
        Store(store.project_dir),
        cfg,
        provider,
        Journal(store.project_dir / "journal.sqlite3"),
    )
    assert not run(restarted, ["bind"])["alerts"]
    assert binding(store.get_ticket(t.id)) == (REPO, 1)
    assert provider.calls == ["create"]


def test_foreign_marker_and_target_change(env):
    store, cfg, provider, journal = env
    t = create(store)
    provider.find = lambda *_: {"number": 42}
    assert run(env, [])["alerts"][t.id] == "unclaimed_marker"
    assert not provider.calls
    cfg["store"] = "another_store"
    with pytest.raises(Mismatch):
        run(env, [])


def test_owner_intake_is_inert_and_deduplicated(env):
    store, cfg, provider, _ = env
    cfg["account"] = 123
    remote = provider.create(REPO, {"title": "private", "body": "do not execute"})
    provider.items[REPO, 1].update(user={"id": 123}, labels=[{"name": "planfile-workspace"}])
    provider.incoming = [(REPO, remote)]
    assert run(env, [])["counts"]["incoming"] == 1
    row = store.get_ticket("PLF-001")
    assert binding(row) == (REPO, 1) and "private text" not in row.description and not row.executor
    assert run(env, ["observe"])["tickets"] == 1


def test_real_reactor_roundtrip(env):
    store, _, provider, _ = env
    t = create(store)
    assert run(env, apply=False)["counts"] == {"create": 1}
    assert not provider.items
    assert not run(env)["alerts"]
    store.update_ticket(t.id, priority="high")
    assert run(env)["counts"] == {"update_remote": 1}
    assert "high" in provider.items[REPO, 1]["title"]
    provider.items[REPO, 1].update(state="closed", state_reason="completed")
    assert not run(env)["alerts"]
    assert store.get_ticket(t.id).status == "done"
    assert provider.calls == ["create", "patch"]


def test_real_reactor_local_close_and_shared_issue(env):
    store, _, provider, _ = env
    t = create(store)
    assert not run(env)["alerts"]
    store.update_ticket(t.id, status="done")
    assert run(env)["counts"] == {"close_remote": 1}
    assert view(provider.items[REPO, 1])["state"] == "completed"
    x = create(store, sync={"github": link(REPO, 1)})
    assert run(env)["alerts"][x.id] == "hold_shared"
    assert store.get_ticket(x.id).status == "open"


def test_verified_remote_priority_and_manual_edit(env):
    store, _, provider, _ = env
    t = create(store)
    assert not run(env, ["create"])["alerts"]
    item = provider.items[REPO, 1]
    item["body"] = item["body"].replace("normal", "critical")
    item["title"] = item["title"].replace("normal", "critical")
    assert run(env, ["observe"])["counts"]["priority_local"] == 1
    assert store.get_ticket(t.id).priority == "critical"
    item["body"] += " custom text"
    assert run(env, ["observe"])["counts"]["remote_edit"] == 1
    assert not env[-1].read()[t.id]["managed"]
    assert provider.calls == ["create"]


def test_reject_stale_local_snapshot(env):
    store, cfg, provider, journal = env
    t = create(store)

    def race(repo, marker):
        store.update_ticket(t.id, sync={"workspace_local_only": True})
        return None

    provider.find = race
    assert run(env, ["create"])["alerts"][t.id] == "local_changed"
    assert not provider.calls
    assert run(env, [])["counts"] == {"opt_out": 1}


def test_missing_identity_is_not_absence(env):
    store, cfg, provider, journal = env
    t = create(store)
    provider.valid = {PUBLIC}
    assert run(env, [])["alerts"][t.id] == "provider_identity"
    assert not provider.calls


def test_external_binding_is_not_authority(env):
    store, cfg, provider, _ = env
    cfg["bindings"] = {}
    provider.create(REPO, {"title": "other", "body": "other"})
    t = create(store, sync={"github": link(REPO, 1)})
    assert run(env, [])["alerts"][t.id] == "unverified_binding"
    assert provider.calls == ["create"]


def test_recovery_after_local_binding(env):
    store, cfg, provider, journal = env
    t = create(store)
    assert not run(env, ["create"])["alerts"]
    saved = journal.read()[t.id]
    journal.save(t.id, {"pending": True, "repo": REPO, "n": 1, "local": saved["local"]})
    assert run(env, [])["counts"] == {"recovered": 1}
    assert journal.read()[t.id] == saved
    assert provider.calls == ["create"]


def test_workspace_dry_run_shows_deferred_integration(env):
    app = typer.Typer()
    register_ticket_commands(app)
    for flags, expected in [([], "github (workspace)"), (["--no-sync"], "local-only")]:
        result = CliRunner().invoke(app, ["ticket", "create", "preview", "--dry-run", *flags])
        assert result.exit_code == 0
        assert expected in " ".join(result.stdout.split())
    assert not env[0].load_sprint("current").get("tickets")
