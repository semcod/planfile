"""Waiting workspace actions get a fair turn within the existing write limit.

Everything is offline: a real Workspace, Store and journal with an isolated provider.
"""

from contextlib import closing
from types import SimpleNamespace

import pytest

from planfile.core.store import Store, Ticket
from planfile.sync import workspace as module
from planfile.sync.state import SyncState
from planfile.sync.workspace import Journal, Workspace, binding, link, projection
from planfile.sync.workspace_github import view

REPO = "example/private"


class Provider:
    valid = {REPO}
    incoming = ()

    def __init__(self):
        self.items = {}
        self.calls = []
        self.lost = False

    def snapshot(self, requests):
        return {(REPO, n): view(self.items[n]) for n in requests[REPO] if n in self.items}

    def find(self, repo, marker, *, ticket=None):
        return next((view(x) for x in self.items.values() if marker in x["body"]), None)

    def create(self, repo, payload):
        self.calls.append(("create", payload["title"].split("]")[0][1:]))
        n = len(self.items) + 1
        self.items[n] = {
            "url": link(repo, n)["url"],
            "number": n,
            "id": str(n),
            "state": "open",
            **payload,
        }
        if self.lost:
            self.lost = False
            raise TimeoutError
        return view(self.items[n])

    def patch(self, repo, old, changes):
        item = self.items[old["number"]]
        assert view(item) == old
        self.calls.append(("patch", item["title"].split("]")[0][1:]))
        if "stateReason" in changes:
            item.update(state="closed", stateReason=changes["stateReason"])
        else:
            item.update(changes)
        return view(item)

    def read(self, repo, n):
        return self.items[n]


def decide(seen):
    """Small stand-in for the optional URIReactor policy."""
    if seen.busy:
        return "retry_busy"
    if seen.pending_create:
        return "bind" if seen.remote == "open" else "hold_pending"
    if seen.remote == "absent":
        return "skip" if seen.status in module.TERMINAL else "create"
    if seen.local_changed and seen.remote_changed:
        return "hold_conflict"
    if seen.status in module.TERMINAL and seen.remote == "open":
        return "close_remote"
    if seen.local_changed and seen.managed and seen.remote == "open":
        return "update_remote"
    return "observe"


POLICY = SimpleNamespace(Observation=SimpleNamespace, decide=decide)


class Bench:
    def __init__(self, root, clock):
        self.root, self.clock = root, clock
        self.store = Store(root)
        (self.store.base_dir / "sync").mkdir(parents=True, exist_ok=True)
        (self.store.base_dir / "sync/workspace.json").write_text("{}")
        identity = SyncState(self.store.base_dir, "github", repository=REPO).store_identity
        self.config = {
            "schema": "planfile.workspace-github/v1",
            "fallback": REPO,
            "store": identity,
            "repositories": {REPO: {"id": 1, "private": True}},
            "limit": 1,
        }
        self.provider = Provider()
        self.journal = Journal(root / "journal.sqlite3")

    def add(self, sprint="current", **data):
        return self.store.create_ticket(
            Ticket(id=self.store.next_id(), name="private", sprint=sprint, **data)
        ).id

    def run(self, *, apply=True):
        # A new Store and Journal each time, as in separate timer runs.
        journal = Journal(self.root / "journal.sqlite3")
        with closing(journal.db):
            worker = Workspace(
                Store(self.root), self.config, self.provider, journal, POLICY, apply=apply
            )
            before = len(self.provider.calls)
            report = worker.run()
        writes = self.provider.calls[before:]
        assert len(writes) <= self.config["limit"]
        return report, writes

    def job(self, ticket):
        return self.journal.read().get(ticket, {})

    def finish(self, *tickets, after=3601):
        """Run until the given tickets have no waiting action; return the number of runs."""
        for count in range(1, 21):
            self.clock.now += after
            self.add()
            self.run()
            if all(not self.job(t).get("error") for t in tickets):
                return count
        raise AssertionError("starved")


@pytest.fixture()
def bench(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    clock = SimpleNamespace(now=1_800_000_000.0)
    monkeypatch.setattr(module.time, "time", lambda: clock.now)
    fixture = Bench(tmp_path, clock)
    with closing(fixture.journal.db):
        yield fixture


def defer(bench, ticket):
    """Record the state that five runs without a free write leave in the journal."""
    for _ in range(5):
        worker = Workspace(
            Store(bench.root),
            {**bench.config, "limit": 0},
            bench.provider,
            bench.journal,
            POLICY,
            apply=True,
        )
        worker.run()
        bench.clock.now = bench.job(ticket)["due"]
    job = bench.job(ticket)
    assert job["error"] == "deferred_budget" and job["attempts"] == 5


def test_five_deferrals_end_while_new_work_keeps_arriving(bench):
    old = bench.add("backlog")
    delays = []
    for _ in range(5):
        # The former order: the new ticket of the current sprint takes the only write.
        bench.add()
        bench.config["limit"] = 0
        report, writes = bench.run()
        assert report["alerts"][old] == "deferred_budget" and not writes
        job = bench.job(old)
        delays.append(job["due"] - int(bench.clock.now))
        bench.clock.now = job["due"]
    assert delays == [60, 120, 240, 480, 960]
    bench.config["limit"] = 1
    bench.add()
    _, writes = bench.run()
    assert writes == [("create", old)]
    assert binding(bench.store.get_ticket(old)) == (REPO, 1)


def test_a_fresh_ticket_of_the_current_sprint_no_longer_wins_every_run(bench):
    old = bench.add("backlog")
    bench.add()
    for _ in range(2):
        _, writes = bench.run()
        if ("create", old) in writes:
            break
        bench.clock.now = max(bench.clock.now + 300, bench.job(old)["due"])
        bench.add()
    assert writes == [("create", old)]


def test_terminal_action_and_unbound_issue_both_progress(bench):
    closing = bench.add("backlog")
    bench.run()
    bench.store.update_ticket(closing, status="done")
    unbound = bench.add("backlog")
    defer(bench, closing)
    assert bench.finish(closing, unbound) <= 4
    assert view(bench.provider.items[1])["state"] == "completed"
    assert bench.provider.calls.count(("create", unbound)) == 1
    assert bench.provider.calls.count(("patch", closing)) == 1


def test_waiting_work_leaves_half_of_the_writes_to_fresh_work(bench):
    waiting = [bench.add("backlog") for _ in range(6)]
    defer(bench, waiting[0])
    bench.clock.now += 3600
    fresh = [bench.add() for _ in range(6)]
    bench.config["limit"] = 4
    _, writes = bench.run()
    assert [t for _, t in writes] == waiting[:2] + fresh[:2]


def test_unused_writes_return_to_waiting_work(bench):
    waiting = [bench.add("backlog") for _ in range(6)]
    defer(bench, waiting[0])
    bench.clock.now += 3600
    bench.config["limit"] = 4
    _, writes = bench.run()
    assert [t for _, t in writes] == waiting[:4]


def test_fresh_work_waits_its_turn_but_is_not_starved(bench):
    first = [bench.add("backlog") for _ in range(3)]
    defer(bench, first[0])
    fresh = bench.add()
    assert bench.finish(*first, fresh) <= 5


def test_longest_wait_goes_first_and_ties_follow_the_number(bench):
    tickets = [bench.add("backlog") for _ in range(11)]
    defer(bench, tickets[0])
    bench.clock.now += 3600
    bench.journal.save(tickets[7], {**bench.job(tickets[7]), "since": 1})
    bench.config["limit"] = 11
    _, writes = bench.run()
    assert [t for _, t in writes] == [tickets[7], *tickets[:7], *tickets[8:]]


def test_due_time_is_honored(bench):
    old = bench.add("backlog")
    defer(bench, old)
    bench.clock.now -= 1
    before = bench.job(old)
    fresh = bench.add()
    report, writes = bench.run()
    assert writes == [("create", fresh)]
    assert report["alerts"] == {old: "deferred_budget"} and bench.job(old) == before


def test_zero_limit_defers_everything_and_writes_nothing(bench):
    old = bench.add("backlog")
    defer(bench, old)
    fresh = bench.add()
    bench.config["limit"] = 0
    report, writes = bench.run()
    assert not writes and report["alerts"] == dict.fromkeys([old, fresh], "deferred_budget")
    assert bench.job(old)["attempts"] == 6


def test_dry_run_changes_neither_the_journal_nor_the_provider(bench):
    old = bench.add("backlog")
    defer(bench, old)
    bench.add()
    before = (bench.root / "journal.sqlite3").read_bytes()
    report, writes = bench.run(apply=False)
    assert report["counts"] == {"create": 2} and not writes and not bench.provider.items
    assert (bench.root / "journal.sqlite3").read_bytes() == before


def test_lost_reply_is_recovered_by_reading_and_never_created_twice(bench):
    old = bench.add("backlog")
    defer(bench, old)
    bench.provider.lost = True
    report, _ = bench.run()
    assert report["alerts"][old] == "TimeoutError" and bench.job(old)["pending"]
    assert bench.finish(old) <= 2
    assert bench.provider.calls.count(("create", old)) == 1
    assert binding(bench.store.get_ticket(old)) == (REPO, 1)
    calls = list(bench.provider.calls)
    bench.config["limit"] = 0
    bench.run()
    assert bench.provider.calls == calls


def test_busy_ticket_is_held_without_using_a_write(bench):
    old = bench.add("backlog")
    defer(bench, old)
    bench.store.update_ticket(old, execution={"assigned_to": "someone"})
    fresh = bench.add()
    report, writes = bench.run()
    assert writes == [("create", fresh)] and report["alerts"] == {old: "retry_busy"}


def test_ticket_altered_during_the_run_is_not_written(bench, monkeypatch):
    old = bench.add("backlog")
    defer(bench, old)
    find = bench.provider.find

    def edit(*args, **kwargs):
        Store(bench.root).update_ticket(old, name="edited meanwhile")
        return find(*args, **kwargs)

    monkeypatch.setattr(bench.provider, "find", edit)
    report, writes = bench.run()
    assert report["alerts"][old] == "local_changed" and not writes


def test_projection_of_a_waiting_ticket_is_unchanged(bench):
    old = bench.add("backlog")
    defer(bench, old)
    bench.run()
    marker = f"<!-- planfile:deduplication-key={REPO}:{bench.config['store']}:{old} -->"
    expected = projection(old, {"status": "open", "priority": "normal"}, marker)
    assert {k: bench.provider.items[1][k] for k in expected} == expected


@pytest.fixture()
def busy_issue(bench):
    """The last observation preceded a long-running assignment."""
    t = bench.add()
    assert bench.run()[1] == [("create", t)]
    bench.store.update_ticket(t, status="in_progress", execution={"assigned_to": "writer"})
    report, writes = bench.run()
    assert not writes and report["alerts"] == {t: "retry_busy"}
    entry = bench.job(t)
    # Reopen the persistent journal as it looks after seven busy cycles.
    bench.journal.save(t, {**entry, "attempts": 7, "due": int(bench.clock.now) + 3600})
    bench.clock.now += 1
    return t


@pytest.mark.parametrize(
    ("status", "reason"), [("done", "completed"), ("canceled", "not_planned"), ("review", "open")]
)
def test_release_rechecks_a_managed_binding_once(bench, busy_issue, status, reason):
    t = busy_issue
    bench.store.update_ticket(t, status=status, execution={"assigned_to": None})
    before = bench.job(t)
    action = "update_remote" if status == "review" else "close_remote"
    report, writes = bench.run(apply=False)
    assert report["counts"] == {action: 1} and not writes and bench.job(t) == before

    report, writes = bench.run()
    assert not report["alerts"] and writes == [("patch", t)]
    item = bench.provider.items[1]
    assert view(item)["state"] == reason
    if status == "review":
        assert "`review`" in item["body"]
    assert bench.job(t)["local"] == [status, "normal"]
    assert "due" not in bench.job(t)
    assert bench.run()[1] == []


@pytest.mark.parametrize(
    "execution",
    [
        {"assigned_to": "writer"},
        {"state": "claimed"},
        {"state": "running"},
        {"lease_expires_at": "2000-01-01T00:00:00+00:00"},
        {"lease_expires_at": "2100-01-01T00:00:00+00:00"},
    ],
)
def test_active_or_uncleared_ownership_preserves_the_deadline(bench, busy_issue, execution):
    t = busy_issue
    bench.store.update_ticket(t, execution={"assigned_to": None, "state": "ready", **execution})
    before = bench.job(t)
    report, writes = bench.run()
    assert report["alerts"] == {t: "retry_busy"} and not writes and bench.job(t) == before


@pytest.mark.parametrize(
    "change",
    [
        {"error": "deferred_budget"},
        {"error": "rate_limited"},
        {"error": "hold_conflict"},
        {"error": "TimeoutError"},
        {"pending": True},
        {"phase": "dispatched"},
        {"managed": False},
        {"managed": 1},
        {"n": 2},
        {"node": "changed"},
        {"repo": "other/repo"},
        {"remote": None},
        {"local": None},
    ],
)
def test_other_waits_and_incomplete_bindings_keep_their_deadlines(bench, busy_issue, change):
    t = busy_issue
    bench.store.update_ticket(t, status="done")
    before = {**bench.job(t), **change}
    bench.journal.save(t, before)
    report, writes = bench.run()
    assert report["alerts"] == {t: before["error"]} and not writes and bench.job(t) == before


def test_release_respects_remote_edits(bench, busy_issue):
    t = busy_issue
    bench.store.update_ticket(t, status="done")
    bench.provider.items[1]["body"] += "\nEdited by the owner"
    report, writes = bench.run()
    assert report["alerts"] == {t: "hold_conflict"} and not writes
    assert bench.provider.items[1]["state"] == "open"


def test_release_does_not_spend_a_missing_write(bench, busy_issue):
    t = busy_issue
    bench.store.update_ticket(t, status="done")
    bench.config["limit"] = 0
    report, writes = bench.run()
    assert report["alerts"] == {t: "deferred_budget"} and not writes


def test_reacquired_before_write_stays_open(bench, busy_issue, monkeypatch):
    t = busy_issue
    bench.store.update_ticket(t, status="review", execution={"assigned_to": None})
    snapshot = bench.provider.snapshot

    def reacquire(requests):
        Store(bench.root).update_ticket(t, status="in_progress", execution={"assigned_to": "next"})
        return snapshot(requests)

    monkeypatch.setattr(bench.provider, "snapshot", reacquire)
    report, writes = bench.run()
    assert report["alerts"] == {t: "local_changed"} and not writes


def test_shared_binding_does_not_wake(bench, busy_issue):
    t = busy_issue
    bench.store.update_ticket(t, status="done")
    bench.add(sync={"github": link(REPO, 1)})
    before = bench.job(t)
    report, writes = bench.run()
    assert report["alerts"][t] == "retry_busy" and not writes and bench.job(t) == before


def test_released_unchanged_projection_clears_the_wait_without_a_patch(bench, busy_issue):
    t = busy_issue
    bench.store.update_ticket(t, status="open", execution={"assigned_to": None})
    report, writes = bench.run()
    assert not report["alerts"] and not writes
    assert "error" not in bench.job(t)


def test_unbound_ticket_does_not_repeat_a_search(bench, monkeypatch):
    t = bench.add(execution={"assigned_to": "writer"})
    assert bench.run()[0]["alerts"] == {t: "retry_busy"}
    before = bench.job(t)
    bench.store.update_ticket(t, execution={"assigned_to": None})
    monkeypatch.setattr(bench.provider, "find", lambda *a, **k: pytest.fail("unexpected search"))
    report, writes = bench.run()
    assert report["alerts"] == {t: "retry_busy"} and not writes and bench.job(t) == before


def test_invalid_saved_identity_cannot_wake_a_release(bench, busy_issue):
    t = busy_issue
    bench.store.update_ticket(t, status="done")
    job = bench.job(t)
    # True and 1 compare equal, but a JSON boolean cannot attest issue number 1.
    for change in (
        {"n": True},
        {"remote": {**job["remote"], "number": True}},
        {"remote": {**job["remote"], "revision": ""}},
        {"remote": {**job["remote"], "url": link(REPO, 2)["url"]}},
    ):
        before = {**job, **change}
        bench.journal.save(t, before)
        report, writes = bench.run()
        assert report["alerts"] == {t: "retry_busy"} and not writes and bench.job(t) == before
