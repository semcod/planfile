"""Offline workspace tests. The optional sibling policy is exercised when installed."""

import os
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
        return {key: view(x) for key, x in self.items.items() if key[1] in requests.get(key[0], ())}

    def find(self, repo, marker, *, ticket=None):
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
def open_journal(tmp_path, request):
    def open_connection():
        journal = Journal(tmp_path / "journal.sqlite3")
        request.addfinalizer(journal.db.close)
        return journal

    return open_connection


@pytest.fixture()
def env(tmp_path, monkeypatch, open_journal):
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
    return store, cfg, Transport(), open_journal()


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


class ProjectionObservation(SimpleNamespace):
    terminal_projection_matches = False


@pytest.mark.parametrize(("status", "reason"), [("done", "completed"), ("canceled", "not_planned")])
def test_terminal_agreement_is_observed_without_a_second_effect(env, status, reason):
    store, _, provider, journal = env
    t = create(store)
    assert not run(env, ["create"])["alerts"]
    store.update_ticket(t.id, status=status)
    provider.items[REPO, 1].update(state="closed", stateReason=reason)
    original = store.get_ticket(t.id)
    baseline = journal.read()[t.id]
    journal.save(t.id, {**baseline, "error": "hold_conflict", "due": 1})
    policy = SimpleNamespace(Observation=ProjectionObservation, decide=Mock(return_value="observe"))
    assert Workspace(*env, policy, apply=False).run()["counts"] == {"observe": 1}
    assert policy.decide.call_args.args[0].terminal_projection_matches is True
    assert journal.read()[t.id]["error"] == "hold_conflict"
    assert not Workspace(*env, policy, apply=True).run()["alerts"]
    assert policy.decide.call_args.args[0].terminal_projection_matches is True
    saved = journal.read()[t.id]
    assert "error" not in saved and saved["local"] == [status, "normal"]
    assert saved["remote"] == {**baseline["remote"], "state": reason}
    assert not Workspace(*env, policy, apply=True).run()["alerts"]
    assert policy.decide.call_args.args[0].terminal_projection_matches is False
    assert journal.read()[t.id] == saved
    assert store.get_ticket(t.id) == original
    assert provider.calls == ["create"]


@pytest.mark.parametrize(
    "drift",
    ["title", "body", "baseline", "priority", "reason", "job_node", "old_state", "managed"],
)
def test_terminal_agreement_requires_the_original_open_projection(env, drift):
    store, _, provider, journal = env
    t = create(store)
    assert not run(env, ["create"])["alerts"]
    store.update_ticket(t.id, status="done", priority="high" if drift == "priority" else "normal")
    item = provider.items[REPO, 1]
    item.update(state="closed", stateReason="not_planned" if drift == "reason" else "completed")
    job = journal.read()[t.id]
    if drift in {"title", "body"}:
        item[drift] += " edit"
    elif drift == "baseline":
        # Two identical payloads are insufficient if the baseline was already edited.
        item["body"] += " edit"
        job["remote"]["revision"] = view(item)["revision"]
    elif drift == "job_node":
        job["node"] = "another"
    elif drift == "old_state":
        job["remote"]["state"] = "not_planned"
    elif drift == "managed":
        job["managed"] = False
    journal.save(t.id, job)
    policy = SimpleNamespace(
        Observation=ProjectionObservation, decide=Mock(return_value="hold_conflict")
    )
    result = Workspace(*env, policy, apply=True).run()
    assert result["alerts"] == {t.id: "hold_conflict"}
    assert policy.decide.call_args.args[0].terminal_projection_matches is False
    assert provider.calls == ["create"]


def test_terminal_agreement_accepts_trailing_managed_description_section(env):
    store, _, provider, journal = env
    t = create(store)
    assert not run(env, ["create"])["alerts"]
    store.update_ticket(t.id, status="done")
    item = provider.items[REPO, 1]
    base_body = item["body"]
    item["body"] = (
        f"{base_body}\n\n"
        "<!-- planfile:description:start -->\n"
        f"{base_body}\n\n**Ticket impact radar (advisory)**\n"
        "<!-- planfile:description:end -->"
    )
    item.update(state="closed", stateReason="completed")
    baseline = journal.read()[t.id]
    journal.save(t.id, {**baseline, "error": "hold_conflict", "due": 1})
    policy = SimpleNamespace(Observation=ProjectionObservation, decide=Mock(return_value="observe"))
    assert Workspace(*env, policy, apply=False).run()["counts"] == {"observe": 1, "remote_edit": 1}
    assert policy.decide.call_args.args[0].terminal_projection_matches is True
    assert not Workspace(*env, policy, apply=True).run()["alerts"]
    saved = journal.read()[t.id]
    assert "error" not in saved
    assert saved["managed"] is False
    assert saved["local"] == ["done", "normal"]
    assert saved["remote"] == view(item)
    assert provider.calls == ["create"]


def _with_managed_description(body, suffix=""):
    return (
        f"{body}\n\n<!-- planfile:description:start -->\n{body}\n"
        f"<!-- planfile:description:end -->{suffix}"
    )


@pytest.mark.parametrize("status, reason", [("done", "COMPLETED"), ("canceled", "NOT_PLANNED")])
def test_finished_ticket_closes_issue_with_appended_managed_description(env, status, reason):
    store, _, provider, journal = env
    t = create(store)
    assert not run(env, ["create"])["alerts"]
    store.update_ticket(t.id, status=status)
    item = provider.items[REPO, 1]
    item["body"] = _with_managed_description(item["body"])
    body = item["body"]
    policy = SimpleNamespace(
        Observation=ProjectionObservation, decide=Mock(return_value="close_remote")
    )
    assert not Workspace(*env, policy, apply=True).run()["alerts"]
    seen = policy.decide.call_args.args[0]
    assert (seen.local_changed, seen.remote_changed) == (True, False)
    assert seen.terminal_projection_matches is False
    assert (item["state"], item["stateReason"], item["body"]) == ("closed", reason, body)
    assert journal.read()[t.id]["remote"] == view(item)


@pytest.mark.parametrize("drift", ["suffix", "title", "unfinished"])
def test_open_issue_with_another_difference_still_counts_as_changed(env, drift):
    store, _, provider, _ = env
    t = create(store)
    assert not run(env, ["create"])["alerts"]
    store.update_ticket(t.id, status="review" if drift == "unfinished" else "done")
    item = provider.items[REPO, 1]
    item["body"] = _with_managed_description(
        item["body"], "\nhuman note" if drift == "suffix" else ""
    )
    if drift == "title":
        item["title"] += " edited"
    policy = SimpleNamespace(
        Observation=ProjectionObservation, decide=Mock(return_value="hold_conflict")
    )
    assert Workspace(*env, policy, apply=True).run()["alerts"] == {t.id: "hold_conflict"}
    assert policy.decide.call_args.args[0].remote_changed is True
    assert provider.calls == ["create"]


@pytest.mark.parametrize(
    "drift",
    ["prefix_edit", "suffix_edit", "duplicate_markers", "inverted_markers", "title_edit"],
)
def test_terminal_agreement_rejects_untrusted_description_edits(env, drift):
    store, _, provider, journal = env
    t = create(store)
    assert not run(env, ["create"])["alerts"]
    store.update_ticket(t.id, status="done")
    item = provider.items[REPO, 1]
    base_body = item["body"]
    if drift == "prefix_edit":
        item["body"] = (
            f"{base_body}\nhuman note\n\n"
            "<!-- planfile:description:start -->\nadvisory\n<!-- planfile:description:end -->"
        )
    elif drift == "suffix_edit":
        item["body"] = (
            f"{base_body}\n\n"
            "<!-- planfile:description:start -->\nadvisory\n<!-- planfile:description:end -->\nhuman"
        )
    elif drift == "duplicate_markers":
        item["body"] = (
            f"{base_body}\n\n"
            "<!-- planfile:description:start -->\na\n<!-- planfile:description:end -->\n"
            "<!-- planfile:description:start -->\nb\n<!-- planfile:description:end -->"
        )
    elif drift == "inverted_markers":
        item["body"] = (
            f"{base_body}\n\n"
            "<!-- planfile:description:end -->\na\n<!-- planfile:description:start -->"
        )
    elif drift == "title_edit":
        item["body"] = (
            f"{base_body}\n\n"
            "<!-- planfile:description:start -->\nadvisory\n<!-- planfile:description:end -->"
        )
        item["title"] += " edited"
    item.update(state="closed", stateReason="completed")
    policy = SimpleNamespace(
        Observation=ProjectionObservation, decide=Mock(return_value="hold_conflict")
    )
    result = Workspace(*env, policy, apply=True).run()
    assert result["alerts"] == {t.id: "hold_conflict"}
    assert policy.decide.call_args.args[0].terminal_projection_matches is False
    assert provider.calls == ["create"]


def test_old_policy_receives_the_original_conflict_inputs(env):
    store, _, provider, _ = env
    t = create(store)
    assert not run(env, ["create"])["alerts"]
    store.update_ticket(t.id, status="done")
    provider.items[REPO, 1].update(state="closed", stateReason="completed")
    policy = SimpleNamespace(Observation=SimpleNamespace, decide=Mock(return_value="hold_conflict"))
    result = Workspace(*env, policy, apply=True).run()
    obs = policy.decide.call_args.args[0]
    assert not hasattr(obs, "terminal_projection_matches")
    assert obs.local_changed and obs.remote_changed and obs.managed
    assert result["alerts"] == {t.id: "hold_conflict"}
    assert provider.calls == ["create"]


def test_real_reactor_simultaneous_completion_with_optional_proof(env):
    policy = pytest.importorskip("urireactor.planfile_sync")
    store, _, provider, journal = env
    ticket = create(store)
    assert not run(env)["alerts"]
    store.update_ticket(ticket.id, status="done")
    provider.items[REPO, 1].update(state="closed", stateReason="completed")
    result = run(env)
    if hasattr(policy.Observation, "terminal_projection_matches"):
        assert not result["alerts"] and result["counts"] == {"observe": 1}
        assert journal.read()[ticket.id]["remote"]["state"] == "completed"
    else:
        assert result["alerts"] == {ticket.id: "hold_conflict"}
        assert journal.read()[ticket.id]["remote"]["state"] == "open"
    assert provider.calls == ["create"]


@pytest.mark.parametrize("side", ["local", "remote", "local_during_read"])
def test_terminal_agreement_rechecks_the_snapshot_before_recording_it(env, side, monkeypatch):
    store, _, provider, journal = env
    t = create(store)
    assert not run(env, ["create"])["alerts"]
    store.update_ticket(t.id, status="done")
    provider.items[REPO, 1].update(state="closed", stateReason="completed")
    before = journal.read()[t.id]
    original_read = provider.read

    def read(repo, n):
        if side == "local_during_read":
            store.update_ticket(t.id, priority="high")
        return original_read(repo, n)

    monkeypatch.setattr(provider, "read", read)

    def decide(obs):
        assert obs.terminal_projection_matches is True
        if side == "local":
            store.update_ticket(t.id, priority="high")
        elif side == "remote":
            provider.items[REPO, 1]["body"] += " changed during readback"
        return "observe"

    policy = SimpleNamespace(Observation=ProjectionObservation, decide=decide)
    result = Workspace(*env, policy, apply=True).run()
    expected = "terminal_issue_changed" if side == "remote" else "local_changed"
    assert result["alerts"] == {t.id: expected}
    saved = journal.read()[t.id]
    assert saved["remote"] == before["remote"] and saved["local"] == before["local"]
    assert provider.calls == ["create"]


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


def interrupted(env, *, absent=False, status="done"):
    store, _, provider, journal = env
    t = create(store).id
    provider.lost = True
    assert run(env, ["create"])["alerts"][t] == "TimeoutError"
    provider.lost = False
    if absent:
        provider.items.clear()
    store.update_ticket(t, status=status)
    journal.save(t, {**journal.read()[t], "due": 0})
    assert run(env, [])["alerts"][t] == "pending_revision_changed"
    return t


def recover(env, t, revision=None, *, replace=False):
    worker = Workspace(*env, None, apply=revision is not None)
    return worker.reconcile_create(t, expect=revision, replace_missing=replace)


@pytest.mark.parametrize("absent", [False, True])
def test_recovery_keeps_completion_and_original_projection(env, absent):
    store, _, provider, journal = env
    t = interrupted(env, absent=absent)
    before = journal.read()
    preview = recover(env, t)
    assert preview["action"] == ("replace_missing" if absent else "bind")
    assert not preview["applied"] and "private text" not in str(preview)
    assert journal.read() == before and not binding(store.get_ticket(t))[1]
    revision = preview["revision"]
    with pytest.raises(Mismatch, match="action_changed"):
        recover(env, t, revision, replace=not absent)
    assert journal.read() == before and provider.calls == ["create"]
    result = recover(env, t, revision, replace=absent)
    assert result["applied"] and result["number"] == 1
    assert binding(store.get_ticket(t)) == (REPO, 1)
    assert store.get_ticket(t).status == "done"
    assert journal.read()[t]["local"] == ["open", "normal"]
    assert provider.calls == ["create"] * (1 + absent)
    assert "private text" not in str(provider.items[REPO, 1])
    assert "private title" not in str(provider.items[REPO, 1])
    events = journal.db.execute("SELECT event FROM create_recovery ORDER BY rowid").fetchall()
    assert events == ([("dispatch",)] if absent else []) + [("bind",), ("resolved",)]
    with pytest.raises(Mismatch, match="not_pending"):
        recover(env, t, revision, replace=absent)
    assert run(env, ["close_remote"])["counts"] == {"close_remote": 1}
    assert view(provider.items[REPO, 1])["state"] == "completed"


def test_replacement_timeout_and_restart_only_allow_readback(env):
    store, cfg, provider, _ = env
    t = interrupted(env, absent=True)
    provider.lost = True
    with pytest.raises(TimeoutError):
        recover(env, t, recover(env, t)["revision"], replace=True)
    item = provider.items.pop((REPO, 1))
    restarted = (store, cfg, provider, Journal(store.project_dir / "journal.sqlite3"))
    with pytest.raises(Mismatch, match="readback_only"):
        recover(restarted, t)
    provider.items[REPO, 1] = item
    recover(restarted, t, recover(restarted, t)["revision"])
    assert provider.calls == ["create", "create"]
    assert store.get_ticket(t).status == "done"


def test_restore_baseline_after_interrupted_store_write(env, monkeypatch):
    store, _, provider, journal = env
    t = interrupted(env)
    original = journal.reconciliation

    def stop_after_binding(*args):
        if args[3] == "resolved":
            raise TimeoutError
        original(*args)

    with monkeypatch.context() as m:
        m.setattr(journal, "reconciliation", stop_after_binding)
        with pytest.raises(TimeoutError):
            recover(env, t, recover(env, t)["revision"])
    assert binding(store.get_ticket(t)) == (REPO, 1)
    preview = recover(env, t)
    assert preview["action"] == "restore_baseline"
    recover(env, t, preview["revision"])
    assert provider.calls == ["create"] and journal.read()[t]["managed"]


@pytest.mark.parametrize("drift", ["journal", "local", "remote", "pin"])
def test_stale_recovery_is_read_only(env, drift):
    store, cfg, provider, journal = env
    t = interrupted(env)
    revision = recover(env, t)["revision"]
    if drift == "local":
        store.update_ticket(t, description="edited")
    elif drift == "journal":
        journal.save(t, {**journal.read()[t], "attempts": 8})
    elif drift == "pin":
        cfg["repositories"][REPO]["id"] = 42
    else:
        provider.items.clear()
    before = journal.read()
    with pytest.raises(Mismatch, match="stale_revision"):
        recover(env, t, revision)
    assert journal.read() == before and not binding(store.get_ticket(t))[1]
    assert provider.calls == ["create"]


@pytest.mark.parametrize("problem", ["shared", "excluded", "identity", "edited", "number", "busy"])
def test_refuse_unsafe_recovery(env, problem):
    store, _, provider, journal = env
    t = interrupted(env, status="in_progress" if problem == "busy" else "done")
    if problem == "shared":
        create(store, sync={"github": link(REPO, 1)})
    elif problem == "excluded":
        store.update_ticket(t, sync={"workspace_local_only": True})
    elif problem == "identity":
        provider.valid = set()
    elif problem == "edited":
        provider.items[REPO, 1]["title"] = "other"
    elif problem == "busy":
        store.update_ticket(t, execution={"state": "running", "assigned_to": "other"})
    else:
        journal.save(t, {**journal.read()[t], "n": 9})
    with pytest.raises(Mismatch):
        recover(env, t)
    assert provider.calls == ["create"] and journal.read()[t]["pending"]


def test_recovery_journal_cas_and_edit_after_dispatch(env, monkeypatch):
    store, _, provider, journal = env
    t = interrupted(env, absent=True)
    revision = recover(env, t)["revision"]
    worker = Workspace(*env, None, apply=True)
    journal.save(t, {**journal.read()[t], "attempts": 6})
    with pytest.raises(Mismatch, match="journal_changed"):
        worker.reconcile_create(t, expect=revision, replace_missing=True)
    original = provider.create

    def racing_create(*args):
        store.update_ticket(t, priority="high")
        return original(*args)

    monkeypatch.setattr(provider, "create", racing_create)
    with pytest.raises(Mismatch, match="local_changed"):
        recover(env, t, recover(env, t)["revision"], replace=True)
    assert not binding(store.get_ticket(t))[1]
    recover(env, t, recover(env, t)["revision"])
    assert provider.calls == ["create", "create"]
    assert store.get_ticket(t).priority == "high"


def test_recovery_search_rejects_ambiguous_or_incomplete_pages(monkeypatch):
    from planfile.sync import workspace_github as github

    transport = github.GitHub.__new__(github.GitHub)
    transport.owner = 1
    monkeypatch.setattr(transport, "endpoint", lambda _: "issues")
    item = {
        "number": 1,
        "id": 3,
        "url": "url",
        "state": "open",
        "user": {"id": 1},
        "body": "marker",
        "title": "[PLF-42]",
    }
    prs = [{"pull_request": {}}] * 100
    for pages, cause in [
        ([prs, [item, item]], "duplicate_marker"),
        ([[{**item, "user": {"id": 2}}]], "marker_author"),
        ([[{**item, "body": ""}]], "possible_edited_issue"),
        ([prs] * 100, "incomplete_search"),
        ([{}], "incomplete_search"),
    ]:
        monkeypatch.setattr(github, "api", Mock(side_effect=pages))
        with pytest.raises(Mismatch, match=cause):
            transport.find(REPO, "marker", ticket="PLF-42")


@pytest.fixture()
def restore_umask(request):
    # workspace.main() sets a process-wide mask, even on a rejected enrollment.
    previous = os.umask(0o077)
    os.umask(previous)
    request.addfinalizer(lambda: os.umask(previous))


@pytest.mark.usefixtures("restore_umask")
def test_recovery_cli_rejects_group_writable_enrollment(env, monkeypatch):
    import json
    import sys

    from planfile.sync import workspace

    store, cfg, _, _ = env
    config = store.base_dir / "sync/workspace.json"
    config.write_text(json.dumps(cfg))
    config.chmod(0o660)
    github = Mock(side_effect=AssertionError("unexpected GitHub access"))
    monkeypatch.setattr(workspace, "GitHub", github)
    cmd = ["workspace", str(store.project_dir), "--reconcile-create", "PLF-42"]
    monkeypatch.setattr(sys, "argv", cmd)
    with pytest.raises(Mismatch, match="^enrollment$"):
        workspace.main()
    github.assert_not_called()
    assert not (config.parent / "workspace.lock").exists()


@pytest.mark.usefixtures("restore_umask")
def test_recovery_cli_isolated_from_scheduled_work(env, monkeypatch, capsys):
    import json
    import sys

    from planfile.sync import workspace

    pytest.importorskip("urireactor.planfile_sync")
    store, cfg, provider, journal = env
    t = interrupted(env, absent=True)
    other = create(store)
    folder = store.base_dir / "sync"
    config = folder / "workspace.json"
    config.write_text(json.dumps(cfg))
    config.chmod(0o600)
    heartbeat = folder / "workspace-status.json"
    heartbeat.write_text("unchanged")
    Journal(folder / "workspace.sqlite3").save(t, journal.read()[t])
    monkeypatch.setattr(workspace, "GitHub", lambda _: provider)
    monkeypatch.setattr(workspace, "Store", lambda _: store)
    cmd = ["workspace", str(store.project_dir)]
    for flags in [
        ["--replace-missing", "--apply"],
        ["--expect-revision", "test"],
        ["--reconcile-create", t, "--apply"],
        ["--reconcile-create", t, "--replace-missing"],
        ["--reconcile-create", "bad"],
    ]:
        monkeypatch.setattr(sys, "argv", cmd + flags)
        with pytest.raises(SystemExit) as exc:
            workspace.main()
        assert exc.value.code == 2
    capsys.readouterr()
    cmd += ["--reconcile-create", t]
    monkeypatch.setattr(sys, "argv", cmd)
    assert workspace.main() == 0
    preview = json.loads(capsys.readouterr().out)
    assert not preview["applied"] and provider.calls == ["create"]
    flags = ["--apply", "--replace-missing", "--expect-revision", preview["revision"]]
    monkeypatch.setattr(sys, "argv", cmd + flags)
    assert workspace.main() == 0
    assert json.loads(capsys.readouterr().out)["applied"]
    assert provider.calls == ["create", "create"]
    assert heartbeat.read_text() == "unchanged"
    assert not binding(store.get_ticket(other.id))[1]
    assert workspace.main() == 2


@pytest.mark.parametrize(
    "alerts, code",
    [
        ({}, 0),
        ({"PLF-1": "retry_busy", "PLF-2": "deferred_budget"}, 0),
        ({"PLF-6": "local_changed"}, 0),
        ({"PLF-3": "hold_transition", "PLF-4": "hold_conflict"}, 0),
        ({"PLF-3": "hold_conflict", "PLF-5": "StoreLockTimeoutError"}, 2),
        ({"org/repo": "identity_changed"}, 2),
    ],
)
def test_scheduled_sync_fails_only_for_hard_alerts(tmp_path, monkeypatch, capsys, alerts, code):
    import json
    import sys

    from planfile.sync import workspace

    monkeypatch.setitem(sys.modules, "urireactor", Mock())
    folder = tmp_path / ".planfile" / "sync"
    folder.mkdir(parents=True)
    (folder / "workspace.json").write_text("{}")
    (folder / "workspace.json").chmod(0o600)
    monkeypatch.setattr(workspace, "GitHub", Mock())
    monkeypatch.setattr(workspace, "Workspace", Mock())
    workspace.Workspace.return_value.run.return_value = {"alerts": alerts}
    monkeypatch.setattr(sys, "argv", ["workspace", str(tmp_path), "--apply"])
    assert workspace.main() == code
    shown = json.loads(capsys.readouterr().out)
    assert shown["alerts"] == alerts
    assert json.loads((folder / "workspace-status.json").read_text())["alerts"] == alerts


def test_classify_alerts_partitions_transient_held_and_hard():
    from planfile.sync.workspace import classify_alerts

    alerts = {
        "PLF-1": "retry_busy",
        "PLF-2": "deferred_budget",
        "PLF-3": "hold_transition",
        "PLF-4": "hold_conflict",
        "PLF-5": "StoreLockTimeoutError",
        "org/repo": "identity_changed",
    }
    classes = classify_alerts(alerts)
    assert classes == {
        "transient": {"PLF-1": "retry_busy", "PLF-2": "deferred_budget"},
        "held": {"PLF-3": "hold_transition", "PLF-4": "hold_conflict"},
        "hard": {"PLF-5": "StoreLockTimeoutError", "org/repo": "identity_changed"},
    }
    merged = {k: v for bucket in classes.values() for k, v in bucket.items()}
    assert merged == alerts


def test_workspace_run_emits_alert_classes_for_hold_conflict(env):
    store, _, _, _ = env
    t = create(store)
    assert not run(env, ["create"])["alerts"]
    store.update_ticket(t.id, status="done")
    policy = SimpleNamespace(
        Observation=ProjectionObservation, decide=Mock(return_value="hold_conflict")
    )
    result = Workspace(*env, policy, apply=True).run()
    assert result["alerts"] == {t.id: "hold_conflict"}
    assert result["alert_classes"] == {
        "transient": {},
        "held": {t.id: "hold_conflict"},
        "hard": {},
    }


def test_read_only_journal_does_not_initialize_or_modify_files(tmp_path):
    path = tmp_path / "workspace.sqlite3"
    with pytest.raises(Mismatch, match="missing_journal"):
        Journal.observe(path)
    assert not list(tmp_path.iterdir())
    journal = Journal(path)
    journal.save("PLF-7", {"n": 7, "node": "NODE_7"})
    journal.db.close()
    before = path.read_bytes(), path.stat().st_mtime_ns
    assert Journal.observe(path) == {"PLF-7": {"n": 7, "node": "NODE_7"}}
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    assert list(tmp_path.iterdir()) == [path]


def test_transport_preserves_rate_limit_headers_without_disclosing_response(monkeypatch):
    import subprocess

    from planfile.sync import workspace_github as transport

    def exhausted(cmd, **kwargs):
        assert "--include" in cmd
        headers = "HTTP/2.0 429 Too Many Requests\nRetry-After: 65\nX-RateLimit-Reset: 2000000060\n"
        raise subprocess.CalledProcessError(1, cmd, output=headers + "\nPRIVATE", stderr="PRIVATE")

    monkeypatch.setattr(transport.subprocess, "run", exhausted)
    with transport.observation_headers(), pytest.raises(transport.RateLimited) as caught:
        transport.api("user")
    assert caught.value.retry_after_seconds == 65
    assert caught.value.retry_at_unix == 2000000060
    assert "PRIVATE" not in str(caught.value)


def test_observation_headers_are_scoped_and_ignore_unrelated_transport_errors(monkeypatch):
    import subprocess

    from planfile.sync import workspace_github as transport

    def fake(cmd, **kwargs):
        if "--include" in cmd:
            if "forbidden" in cmd:
                raise subprocess.CalledProcessError(
                    1, cmd, output="HTTP/2 403 Forbidden\nX-RateLimit-Remaining: 93\n\n{}"
                )
            return SimpleNamespace(stdout="HTTP/2 200 OK\r\nX-Example: 1\r\n\r\n{\"id\": 4}")
        return SimpleNamespace(stdout='{"id": 5}')

    monkeypatch.setattr(transport.subprocess, "run", fake)
    with transport.observation_headers():
        assert transport.api("user") == {"id": 4}
        with pytest.raises(subprocess.CalledProcessError):
            transport.api("forbidden")
    assert transport.api("user") == {"id": 5}


def test_read_only_journal_refuses_active_or_incomplete_storage(tmp_path):
    path = tmp_path / "workspace.sqlite3"
    path.write_bytes(b"synthetic malformed database")
    with pytest.raises(Mismatch, match="journal_unavailable"):
        Journal.observe(path)
    sidecar = tmp_path / "workspace.sqlite3-wal"
    sidecar.touch()
    with pytest.raises(Mismatch, match="journal_busy"):
        Journal.observe(path)
    assert sorted(tmp_path.iterdir()) == [path, sidecar]


def _stub_worker_transport(monkeypatch, transport, run):
    # Git discovery imports the same subprocess module. Only the HTTP
    # adapter should see the fake gh process.
    import subprocess

    monkeypatch.setattr(transport, "subprocess", SimpleNamespace(
        run=run,
        CalledProcessError=subprocess.CalledProcessError,
        SubprocessError=subprocess.SubprocessError,
    ))


@pytest.mark.parametrize(
    ("headers", "expected_after", "expected_reset"),
    [
        ("HTTP/2 403 Forbidden\nX-RateLimit-Remaining: 0\nX-RateLimit-Reset: 2000000060\n", None, 2000000060),
        ("HTTP/2 429 Too Many Requests\nRetry-After: 65\nX-RateLimit-Reset: 2000000060\n", 65, 2000000060),
    ],
)
def test_worker_main_classifies_rate_limits_as_transient(
    tmp_path, monkeypatch, capsys, headers, expected_after, expected_reset
):
    import json
    import subprocess
    import sys
    import types

    from planfile.sync import workspace as ws_mod
    from planfile.sync import workspace_github as transport

    folder = tmp_path / ".planfile" / "sync"
    folder.mkdir(parents=True)
    cfg = folder / "workspace.json"
    cfg.write_text(json.dumps({"account": 1, "repositories": {REPO: {"id": 10, "private": True}}}))
    cfg.chmod(0o600)
    monkeypatch.setitem(sys.modules, "urireactor", types.SimpleNamespace(planfile_sync=object()))
    monkeypatch.setattr(sys, "argv", ["workspace", str(tmp_path), "--apply"])

    def limited(cmd, **kwargs):
        assert cmd[:2] == ["gh", "api"]
        assert "--include" in cmd
        raise subprocess.CalledProcessError(1, cmd, output=headers + "\nPRIVATE", stderr="PRIVATE")

    real_run = subprocess.run
    _stub_worker_transport(monkeypatch, transport, limited)
    rc = ws_mod.main()
    out = capsys.readouterr().out
    report = json.loads(out)
    status_text = (folder / "workspace-status.json").read_text()
    assert rc == 0
    assert report["alert_classes"]["transient"] == {"workspace": "rate_limited"}
    assert report["alert_classes"]["hard"] == {}
    assert report.get("retry_after_seconds") == expected_after
    assert report.get("retry_at_unix") == expected_reset
    assert "PRIVATE" not in out and "PRIVATE" not in status_text
    assert subprocess.run is real_run


def test_worker_main_preserves_hard_failure_for_non_rate_limit_403(
    tmp_path, monkeypatch, capsys
):
    import json
    import subprocess
    import sys
    import types

    from planfile.sync import workspace as ws_mod
    from planfile.sync import workspace_github as transport

    folder = tmp_path / ".planfile" / "sync"
    folder.mkdir(parents=True)
    cfg = folder / "workspace.json"
    cfg.write_text(json.dumps({"account": 1, "repositories": {REPO: {"id": 10, "private": True}}}))
    cfg.chmod(0o600)
    monkeypatch.setitem(sys.modules, "urireactor", types.SimpleNamespace(planfile_sync=object()))
    monkeypatch.setattr(sys, "argv", ["workspace", str(tmp_path), "--apply"])

    def forbidden(cmd, **kwargs):
        assert cmd[:2] == ["gh", "api"]
        assert "--include" in cmd
        raise subprocess.CalledProcessError(
            1, cmd, output="HTTP/2 403 Forbidden\nX-RateLimit-Remaining: 93\n\n{}"
        )

    real_run = subprocess.run
    _stub_worker_transport(monkeypatch, transport, forbidden)
    rc = ws_mod.main()
    report = json.loads(capsys.readouterr().out)
    assert rc == 2
    assert report["alert_classes"]["hard"] == {"workspace": "CalledProcessError"}
    assert report["alert_classes"]["transient"] == {}
    assert subprocess.run is real_run


def test_snapshot_reraises_rate_limited_without_calling_next_batch(monkeypatch):
    from planfile.sync import workspace_github as transport

    calls = []
    monkeypatch.setattr(transport, "api", lambda path, payload=None: {"id": 1})

    def limited_graphql(query, **variables):
        calls.append(query)
        raise transport.RateLimited(retry_after_seconds=30, retry_at_unix=2000000030)

    monkeypatch.setattr(transport, "graphql", limited_graphql)
    repos = {f"example/r{i}": {"id": i + 1, "private": False} for i in range(13)}
    gh = transport.GitHub({"account": 1, "repositories": repos})
    with pytest.raises(transport.RateLimited):
        gh.snapshot({repo: set() for repo in repos})
    assert len(calls) == 1


def test_workspace_run_propagates_rate_limited_from_attempt_and_intake(env):
    from planfile.sync.workspace_github import RateLimited

    store, config, provider, journal = env
    create(store, labels=[f"repo:{REPO}"], integration=["github"])
    provider.create = Mock(side_effect=RateLimited(retry_after_seconds=12))
    with pytest.raises(RateLimited):
        run(env, ["create"])

    provider2 = Transport()
    provider2.incoming = [
        (
            REPO,
            view(
                {
                    "id": "9",
                    "number": 9,
                    "state": "open",
                    "title": "In",
                    "body": "",
                    "url": link(REPO, 9)["url"],
                }
            ),
        )
    ]
    policy = SimpleNamespace(Observation=SimpleNamespace, decide=Mock(return_value="skip"))
    worker2 = Workspace(store, config, provider2, journal, policy, apply=True)
    worker2.intake = Mock(side_effect=RateLimited(retry_after_seconds=15))
    with pytest.raises(RateLimited):
        worker2.run()


def _failed_terminal(env, status="done", **fields):
    store, _, provider, journal = env
    t = create(store, status=status, **fields).id
    journal.save(t, {"error": "retry_busy", "since": 10, "attempts": 6, "due": 12})
    provider.find = Mock(wraps=provider.find)
    return t


@pytest.mark.parametrize("status", ["done", "canceled"])
def test_terminal_skip_survives_restart_without_a_permanent_negative(env, status, open_journal):
    store, cfg, provider, journal = env
    t = _failed_terminal(env, status)
    before = journal.read()[t]
    assert run(env, ["skip"], apply=False)["counts"] == {"skip": 1}
    assert journal.read()[t] == before
    provider.find.assert_not_called()
    original = store.get_ticket(t)
    first = run(env, ["skip"])
    assert first["counts"] == {"skip": 1}
    assert not first["alerts"]
    observed = journal.read()[t]
    assert "error" not in observed and "private text" not in str(observed)
    provider.find.assert_called_once_with(
        REPO, f"<!-- planfile:deduplication-key={REPO}:{cfg['store']}:{t} -->", ticket=t
    )
    restarted = (Store(store.project_dir), cfg, provider, open_journal())
    assert not run(restarted, ["skip"])["alerts"]
    assert provider.find.call_count == 1
    assert journal.read()[t] == observed
    journal.save(t, {**observed, "checked_at": 1})
    assert not run(restarted, ["skip"])["alerts"]
    assert provider.find.call_count == 2
    assert store.get_ticket(t) == original and not provider.calls


@pytest.mark.parametrize("change", ["priority", "route", "pin", "account", "correction"])
def test_terminal_skip_cannot_hide_changes(env, change):
    store, cfg, provider, journal = env
    t = _failed_terminal(env)
    assert not run(env, ["skip"])["alerts"]
    if change == "pin":
        cfg["repositories"][REPO]["id"] += 1
    elif change == "account":
        cfg["account"] = 100
    else:
        store.update_ticket(
            t,
            **{
                "priority": {"priority": "high"},
                "route": {"labels": ["repo:" + PUBLIC]},
                "correction": {"status": "canceled"},
            }[change],
        )
    provider.find.side_effect = Mismatch("incomplete_search")
    result = run(env, [])
    assert result["alert_classes"]["hard"] == {t: "incomplete_search"}
    assert provider.find.call_count == 2
    assert provider.find.call_args.args[0] == (PUBLIC if change == "route" else REPO)
    assert journal.read()[t]["attempts"] == 1
    assert not provider.calls


@pytest.mark.parametrize("issue", ["external_id", "identity", "pinned", "shared", "pending"])
def test_terminal_skip_preserves_conflicting_or_bound_work(env, issue):
    store, cfg, provider, journal = env
    t = _failed_terminal(env)
    assert not run(env, ["skip"])["alerts"]
    if issue == "external_id":
        store.update_ticket(t, external_id="41")
        code = "unresolved_external_id"
    elif issue == "identity":
        provider.valid = {PUBLIC}
        code = "provider_identity"
    elif issue == "pinned":
        cfg["bindings"] = {t: link(REPO, 41)["key"]}
        code = "changed_binding"
    elif issue == "shared":
        provider.create(REPO, {"title": "a", "body": "b"})
        store.update_ticket(t, sync={"github": link(REPO, 1)})
        create(store, sync={"github": link(REPO, 1)})
        code = "hold_shared"
    else:
        journal.save(t, {"repo": REPO, "pending": True, "local": ["done", "normal"]})
        code = "hold_missing"
    result = run(env)
    assert result["alerts"][t] == code
    assert provider.find.call_count == (2 if issue == "pending" else 1)
    if issue == "pending":
        assert journal.read()[t]["pending"]
    assert provider.calls == (["create"] if issue == "shared" else [])


@pytest.mark.parametrize("race", ["ticket", "journal", "route", "fallback"])
def test_terminal_skip_detects_changed_inputs_during_read(env, race, open_journal):
    store, cfg, provider, journal = env
    t = _failed_terminal(env)
    pending = {"repo": REPO, "pending": True, "local": ["done", "normal"]}

    def race_during_search(*args, **kwargs):
        if race == "ticket":
            store.update_ticket(t, description="edited")
        elif race == "journal":
            open_journal().save(t, pending)
        elif race == "fallback":
            cfg["fallback"] = PUBLIC
        else:
            cfg["repositories"][REPO]["id"] += 1

    provider.find.side_effect = race_during_search
    result = run(env, ["skip"])
    if race == "journal":
        assert result["alert_classes"]["hard"] == {t: "journal_changed"}
        assert journal.read()[t] == pending
    else:
        assert result["alerts"][t] == "local_changed"
        assert journal.read()[t]["attempts"] == 7
    assert not provider.calls


def test_terminal_skip_respects_backoff_policy_and_budget(env):
    store, cfg, provider, journal = env
    t = _failed_terminal(env)
    initial = journal.read()[t]
    journal.save(t, {**initial, "due": 10**12})
    assert run(env, [])["alerts"][t] == "retry_busy"
    provider.find.assert_not_called()
    journal.save(t, initial)
    assert run(env, ["hold_missing"])["alerts"][t] == "hold_missing"
    assert journal.read()[t]["attempts"] == 7
    journal.save(t, {**initial, "error": "deferred_budget"})
    cfg["limit"] = 1
    active = create(store)
    assert not run(env)["alerts"]
    assert provider.calls == ["create"]
    assert binding(store.get_ticket(active.id)) == (REPO, 1)
    cfg["limit"] = 0
    assert not run(env)["alerts"]
    assert provider.find.call_count == 3
    assert "error" not in journal.read()[t]


@pytest.mark.parametrize("failure", ["partial", "rate", "timeout", "edited", "marker"])
def test_terminal_skip_requires_full_negative_search(env, failure):
    from planfile.sync.workspace_github import RateLimited

    store, _, provider, journal = env
    t = _failed_terminal(env)
    initial = journal.read()[t]
    if failure == "rate":
        provider.find.side_effect = RateLimited(retry_after_seconds=55)
        with pytest.raises(RateLimited):
            run(env, [])
        assert journal.read()[t] == initial
        return
    if failure == "marker":
        provider.find.return_value = {"number": 7}
        code = "unclaimed_marker"
    elif failure == "timeout":
        provider.find.side_effect = TimeoutError
        code = "TimeoutError"
    else:
        code = "incomplete_search" if failure == "partial" else "possible_edited_issue"
        provider.find.side_effect = Mismatch(code)
    assert run(env, [])["alert_classes"]["hard"] == {t: code}
    job = journal.read()[t]
    assert job["since"] == 10 and job["attempts"] == 7 and job["due"] > 12
    assert not provider.calls


@pytest.mark.parametrize(
    "assignment", [{"assigned_to": "peer"}, {"lease_expires_at": "later"}, {"state": "running"}]
)
def test_terminal_skip_does_not_settle_a_live_assignment(env, assignment):
    store, cfg, provider, journal = env
    t = _failed_terminal(env)
    before = journal.read()[t]
    policy = SimpleNamespace(Observation=SimpleNamespace, decide=Mock(return_value="skip"))
    workspace = Workspace(*env, policy, apply=True)
    row = {**workspace.rows()[t], "execution": assignment}
    workspace.step(t, row, REPO, None, None, False)
    assert policy.decide.call_args.args[0].busy
    assert journal.read()[t] == before
    assert not provider.calls


def test_terminal_skip_follows_archived_issues_and_never_uses_stale_absence(env):
    store, cfg, provider, journal = env
    t = _failed_terminal(env)
    assert not run(env, ["skip"])["alerts"]
    assert store.move_ticket(t, "history-2026-12-30")
    assert not run(env, ["skip"])["alerts"]
    assert not run(env, ["skip"])["alerts"]
    assert provider.find.call_count == 2

    # A new issue may appear later. Neither a future timestamp nor an old
    # observation authorizes treating it as absent or claiming it automatically.
    observed = journal.read()[t]
    journal.save(t, {**observed, "checked_at": 10**12})
    marker = f"<!-- planfile:deduplication-key={REPO}:{cfg['store']}:{t} -->"
    provider.create(REPO, projection(t, {"status": "done", "priority": "normal"}, marker))
    assert run(env, [])["alerts"][t] == "unclaimed_marker"
    assert provider.find.call_count == 3 and provider.calls == ["create"]
    assert not binding(store.get_ticket(t))[0]


def test_terminal_skip_replay_still_consults_policy_and_journal(env):
    _, _, provider, journal = env
    t = _failed_terminal(env)
    assert not run(env, ["skip"])["alerts"]
    observed = journal.read()[t]
    assert run(env, ["create"])["alerts"][t] == "unexpected_terminal_action"
    assert provider.find.call_count == 1 and not provider.calls
    journal.save(t, observed)
    pending = {"pending": True, "repo": REPO, "local": ["done", "normal"]}

    def race(observation):
        journal.save(t, pending)
        return "skip"

    assert run(env, race)["alerts"][t] == "journal_changed"
    assert journal.read()[t] == pending


def test_terminal_skip_leaves_unrecognized_evidence_intact(env):
    _, _, provider, journal = env
    t = _failed_terminal(env)
    initial = journal.read()[t]
    for extra in ({"node": "unresolved"}, {"managed": False}, {"remote": None}, {"pending": False}):
        journal.save(t, {**initial, **extra})
        assert not run(env, ["skip"])["alerts"]
        assert journal.read()[t] == {**initial, **extra}
    assert not provider.calls
