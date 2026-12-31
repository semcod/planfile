"""Regression for root/aggregate store visibility and native integration filter."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import typer
import yaml
from typer.testing import CliRunner

from planfile.cli.groups.sync import register_sync_commands
from planfile.cli.groups.sync.core import _load_tickets_for_sync
from planfile.cli.groups.sync.fleet import discover_fleet_repositories, sync_fleet
from planfile.cli.groups.sync.fleet_audit import audit_fleet_stores, integration_reason


def write(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(obj),encoding="utf-8")

def store(path, tickets, repo=None):
    if repo:
        write(path/".planfile/github.planfile.yaml",{"integrations":{"github":{"repo":repo}}})
    write(path/".planfile/sprints/current.yaml",{"sprint":{"tickets":tickets}})
    return path/".planfile"

def ticket(status="open", integration=None, **extra):
    return {"name":"do not print title","description":"do not print private body","status":status,"integration":integration,**extra}

def test_audit_finds_root_org_nested_stores(tmp_path):
    store(tmp_path,{"PLF-001":ticket()})
    store(tmp_path/"org",{"PLF-001":ticket(integration=["github"])})
    store(tmp_path/"org"/"nested"/"repo",{"PLF-001":ticket(integration=["github"])},repo="org/repo")
    r=audit_fleet_stores(tmp_path,max_depth=4)
    assert r["stores"]==3
    assert r["counts"]["active_records"]==3 and r["counts"]["missing_integration"]==1
    assert len({x["local_locator_sha256"] for x in r["store_observations"]})==3
    assert r["remote_writes"]==r["remote_reads"]==0 and not r["execution_allowed"]
    assert "private body" not in json.dumps(r) and "do not print title" not in json.dumps(r)

def test_shared_root_aggregate_never_infers_single_target(tmp_path):
    store(tmp_path,{"PLF-001":ticket(integration=["github"])},repo="org/aggregate")
    store(tmp_path/"org"/"repo",{"PLF-013":ticket(integration=["github"])},repo="org/repo")
    rows=audit_fleet_stores(tmp_path)["store_observations"]
    assert rows[0]["tickets"][0]["repository_status"]=="target_repository_unspecified"
    assert (tmp_path,"org/aggregate") not in discover_fleet_repositories(tmp_path)

def test_git_root_with_explicit_integration_discovered(tmp_path):
    (tmp_path/".git").mkdir()
    store(tmp_path,{},repo="org/root")
    assert discover_fleet_repositories(tmp_path)==[(tmp_path,"org/root")]

def test_root_tracked_sprints_remain_excluded(tmp_path):
    (tmp_path/".git").mkdir()
    store(tmp_path,{},repo="org/root")
    with patch("planfile.cli.groups.sync.fleet._has_git_tracked_planfile_sprints",return_value=True):
        assert discover_fleet_repositories(tmp_path)==[]

def test_history_symlinks_examples_and_shards(tmp_path):
    base=store(tmp_path,{"PLF-001":ticket(integration=["github"])})
    write(base/"sprints/history-2026.yaml",{"tickets":{"ARCH-001":ticket(integration=["github"])}})
    write(base/"sprints/backlog.shards/tickets-000001-000010.yaml",{"tickets":{"PLF-002":ticket(status="blocked")}})
    store(tmp_path/"examples"/"demo",{"EX-001":ticket()})
    (tmp_path/"copy").symlink_to(tmp_path/"examples"/"demo",target_is_directory=True)
    r=audit_fleet_stores(tmp_path)
    assert r["stores"]==1 and r["counts"]["active_records"]==2
    assert r["counts"]["historical_or_symlink_sources_excluded"]==1
    assert r["scope_limitations"]["symlink_directory"]==1
    assert r["scope_limitations"]["named_directory_excluded"]>=1

def test_local_duplicate_ticket_is_held_without_target(tmp_path):
    base=store(tmp_path,{"PLF-001":ticket(integration=["github"])},repo="org/root")
    write(base/"sprints/backlog.yaml",{"tickets":{"PLF-001":ticket(integration=["github"])}})
    r=audit_fleet_stores(tmp_path)
    t=r["store_observations"][0]["tickets"][0]
    assert t["repository_status"]=="local_ticket_identity_collision" and t["repository_candidate"] is None

def test_explicit_target_and_local_mapping_are_not_acceptance(tmp_path):
    store(tmp_path,{"PLF-001":ticket(integration=["github"],source={"context":{"repository":"org/repo"}},sync={"github":{"id":"12","repository":"org/repo"}})})
    t=audit_fleet_stores(tmp_path)["store_observations"][0]["tickets"][0]
    assert t["repository_candidate"]=="org/repo" and t["reference_status"]=="UNVERIFIED_REMOTE"
    assert t["disposition"]=="HOLD" and not t["execution_allowed"]

def test_explicit_path_is_never_followed(tmp_path):
    store(tmp_path,{"PLF-001":ticket(source={"context":{"repo_path":"/tmp/forbidden"}})})
    t=audit_fleet_stores(tmp_path)["store_observations"][0]["tickets"][0]
    assert t["repository_status"]=="explicit_path_requires_local_verification" and "/tmp/forbidden" not in json.dumps(t)

def test_integration_reason_refuses_missing_and_invalid():
    assert integration_reason({}, "github")=="missing_integration"
    assert integration_reason({"integration":["github",15]}, "github")=="invalid_integration"
    assert integration_reason({"integration":["markdown"]}, "github")=="other_integration"

class NativeFake:
    def is_initialized(self):return True
    def _all_sprint_ids(self):return ["history-2026","current"]
    def load_sprint(self,sid):
        return {"tickets":{"PLF-001":ticket(integration=["github"] if sid.startswith("history-") else None)}}

def test_canonical_current_missing_integration_not_replaced_by_history():
    with patch("planfile.cli.groups.sync.core._load_tickets_v1_format") as legacy:
        selected, source, _, _ = _load_tickets_for_sync(NativeFake(), ".", "github")
    assert selected==[] and source==".planfile/ structure"
    legacy.assert_not_called()

def test_native_empty_does_not_use_legacy_fixture(tmp_path):
    class Empty:
        def is_initialized(self):return True
        def _all_sprint_ids(self):return []
    write(tmp_path/"example.planfile.yaml",{"backlog":{"tickets":{"PLF-999":{"name":"fixture"}}}})
    selected, _, _, _=_load_tickets_for_sync(Empty(),str(tmp_path),"github")
    assert selected==[]

def test_fleet_audit_native_cli_no_sync(tmp_path):
    store(tmp_path,{"PLF-001":ticket()})
    app=typer.Typer()
    register_sync_commands(app)
    with patch("planfile.cli.groups.sync.fleet.sync_integration") as remote:
        result=CliRunner().invoke(app,["sync","fleet-audit",str(tmp_path)])
    assert result.exit_code==0
    assert json.loads(result.output)["counts"]["missing_integration"]==1
    remote.assert_not_called()

def test_fleet_batch_reports_truncation(tmp_path):
    for n in ("one","two","three"):
        store(tmp_path/"org"/n,{},repo="org/"+n)
    with patch("planfile.cli.groups.sync.fleet.sync_integration") as sync:
        r=sync_fleet(tmp_path,max_projects=1,dry_run=True)
    assert r["total_discovered"]==3 and r["scanned"]==1 and r["deferred_by_project_limit"]==2
    assert sync.call_count==1

def test_explicit_operational_store_is_read_without_bootstrap(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    ext=store(tmp_path/"operational",{"PLF-001":ticket()})
    before={p.relative_to(tmp_path):p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    r=audit_fleet_stores(root,extra_stores=[ext])
    after={p.relative_to(tmp_path):p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert before==after and r["stores"]==1 and r["store_observations"][0]["scope"]=="explicit_operational"


@pytest.fixture
def lock_directory(monkeypatch):
    """Refuse access inside a directory, as the kernel does without r-x; works for root too."""
    locked: list[Path] = []

    def refuse(name: str, own: bool) -> None:
        original = getattr(Path, name)

        def guarded(self, *args, **kwargs):
            if any(d in self.parents or (own and self == d) for d in locked):
                raise PermissionError(13, "Permission denied", str(self))
            return original(self, *args, **kwargs)

        monkeypatch.setattr(Path, name, guarded)

    for name in ("is_symlink", "is_dir", "is_file", "exists", "stat", "open", "read_text", "read_bytes"):
        refuse(name, own=False)
    for name in ("iterdir", "glob", "rglob"):
        refuse(name, own=True)
    return locked.append


def test_unreadable_directory_is_a_gap_and_not_a_failed_audit(tmp_path, lock_directory):
    store(tmp_path/"a-locked",{"PLF-001":ticket()})
    store(tmp_path/"readable",{"PLF-001":ticket()})
    lock_directory(tmp_path/"a-locked")
    app=typer.Typer()
    register_sync_commands(app)
    result=CliRunner().invoke(app,["sync","fleet-audit",str(tmp_path)])
    assert result.exit_code==0
    r=json.loads(result.output)
    assert r["status"]=="OBSERVATION_ONLY" and r["stores"]==1
    assert r["scope_limitations"]["unreadable_directory"]==1
    assert r["scan_complete_within_declared_bounds"] is False


def test_unreadable_store_does_not_hide_the_directories_below_it(tmp_path, lock_directory):
    locked=store(tmp_path/"org",{"PLF-001":ticket()})
    store(tmp_path/"org"/"nested",{"PLF-001":ticket()})
    lock_directory(locked)
    r=audit_fleet_stores(tmp_path)
    assert any(x["counts"].get("active_records")==1 for x in r["store_observations"])
    assert r["scan_complete_within_declared_bounds"] is False


def test_missing_explicit_store_makes_the_audit_incomplete(tmp_path, lock_directory):
    ext=store(tmp_path/"operational",{"PLF-001":ticket()})
    root=tmp_path/"workspace"
    root.mkdir()
    lock_directory(tmp_path/"operational")
    r=audit_fleet_stores(root,extra_stores=[ext])
    assert r["scope_limitations"]["explicit_store_unreadable"]==1
    assert r["scan_complete_within_declared_bounds"] is False
