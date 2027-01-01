"""A relative due time has no date until its event is confirmed.

The tests use the installed ``uritime-urt``. Where it is not installed, a stand-in
with the same five names takes its place, because the package is optional.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from types import ModuleType, SimpleNamespace

import pytest
from typer.testing import CliRunner

from planfile import Planfile
from planfile.cli.commands import app
from planfile.relative_due import RelativeDueError, confirm_event, evaluate, set_rule

PR = "https://github.com/example/project/pull/7#merged"
NOW = datetime(2027, 1, 10, tzinfo=timezone.utc)


def _stand_in() -> dict[str, ModuleType]:
    class URTError(ValueError):
        pass

    def normalize(document):
        if ":" not in document["anchor"] or not re.fullmatch(r"-?PT\d+H", document["offset"]):
            raise URTError("invalid relative document")
        return dict(document)

    def parse_instant(value):
        if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(Z|[+-]\d\d:\d\d)", value):
            raise URTError("invalid instant")
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)

    def expand(document, *, after, before, anchors):
        hours = int(document["offset"].replace("PT", "").removesuffix("H"))
        due = parse_instant(anchors[document["anchor"]]) + timedelta(hours=hours)
        return [SimpleNamespace(due=due)] if after <= due < before else []

    package, timeutil = ModuleType("uritime_urt"), ModuleType("uritime_urt.timeutil")
    vars(package).update(URTError=URTError, normalize=normalize, expand=expand, timeutil=timeutil, __path__=[])
    vars(timeutil).update(
        parse_instant=parse_instant, format_instant=lambda value: value.strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    return {"uritime_urt": package, "uritime_urt.timeutil": timeutil}


@pytest.fixture(autouse=True)
def urt(monkeypatch):
    if importlib.util.find_spec("uritime_urt") is None:
        for name, module in _stand_in().items():
            monkeypatch.setitem(sys.modules, name, module)


@pytest.fixture
def pf(tmp_path):
    return Planfile(str(tmp_path))


@pytest.fixture
def ticket(pf):
    return pf.create_ticket("Check the release")


def _set(pf, ticket, **changes):
    return set_rule(pf, ticket.id, **{"after": PR, "offset": "PT48H", "actor": "test", **changes})


def _confirm(pf, ticket, **changes):
    values = {"at": "2027-01-08T14:00:00+01:00", "reference": PR, "actor": "test", "now": NOW, **changes}
    return confirm_event(pf, ticket.id, **values)


def test_ticket_waits_without_a_date_until_the_event_is_confirmed(pf, ticket):
    assert evaluate(pf, ticket.id)["state"] == "none"
    waiting = _set(pf, ticket)
    assert (waiting["state"], waiting["due_at"], waiting["event"]) == ("waiting", None, None)

    confirmed = _confirm(pf, ticket)
    assert (confirmed["state"], confirmed["due_at"]) == ("scheduled", "2027-01-10T13:00:00Z")
    assert confirmed["event"] == {"at": "2027-01-08T13:00:00Z", "reference": PR}
    later = datetime(2027, 1, 10, 13, tzinfo=timezone.utc)
    assert evaluate(Planfile(str(pf.store.project_dir)), ticket.id, now=later)["state"] == "due"


def test_due_time_does_not_change_the_ticket_itself(pf, ticket):
    before = pf.get_ticket(ticket.id).model_dump(exclude={"outputs", "updated_at"})
    _set(pf, ticket)
    _confirm(pf, ticket)
    assert pf.get_ticket(ticket.id).model_dump(exclude={"outputs", "updated_at"}) == before


def test_a_confirmed_time_is_immutable_and_a_replay_is_harmless(pf, ticket):
    _set(pf, ticket)
    first = _confirm(pf, ticket)
    assert _confirm(pf, ticket) == first
    with pytest.raises(RelativeDueError, match="already confirmed"):
        _confirm(pf, ticket, at="2027-01-09T12:00:00Z")
    assert evaluate(pf, ticket.id, now=NOW) == first


def test_the_latest_rule_applies_and_another_event_needs_its_own_confirmation(pf, ticket):
    _set(pf, ticket)
    _confirm(pf, ticket)
    assert _set(pf, ticket, offset="PT1H")["due_at"] == "2027-01-08T14:00:00Z"
    assert _set(pf, ticket, after=PR.replace("7", "8"))["state"] == "waiting"
    assert _set(pf, ticket)["due_at"] == "2027-01-10T13:00:00Z"


@pytest.mark.parametrize("changes", [{"after": "after-the-merge"}, {"offset": "two days"}])
def test_an_invalid_rule_is_refused(pf, ticket, changes):
    with pytest.raises(RelativeDueError):
        _set(pf, ticket, **changes)
    assert evaluate(pf, ticket.id)["state"] == "none"


@pytest.mark.parametrize("changes", [{"at": "2027-01-11T00:00:00Z"}, {"at": "yesterday"}, {"reference": " "}])
def test_an_unproven_event_is_refused(pf, ticket, changes):
    _set(pf, ticket)
    with pytest.raises(RelativeDueError):
        _confirm(pf, ticket, **changes)
    assert evaluate(pf, ticket.id)["state"] == "waiting"


def test_confirming_needs_a_rule_and_an_existing_ticket(pf, ticket):
    with pytest.raises(RelativeDueError, match="no relative due rule"):
        _confirm(pf, ticket)
    with pytest.raises(RelativeDueError, match="ticket not found"):
        evaluate(pf, "PLF-99999")


def test_a_ticket_with_an_opaque_result_is_left_alone(pf):
    ticket = pf.create_ticket("Opaque result", outputs={"result": "deployed"})
    with pytest.raises(RelativeDueError, match="ticket_output_result_not_object"):
        _set(pf, ticket)
    assert pf.get_ticket(ticket.id).outputs.result == "deployed"


def test_cli_without_urt_explains_what_is_missing(pf, ticket, monkeypatch):
    monkeypatch.chdir(pf.store.project_dir)
    monkeypatch.setitem(sys.modules, "uritime_urt", None)
    shown = CliRunner().invoke(app, ["ticket", "due", "show", ticket.id])
    assert shown.exit_code == 0 and "no relative due time" in shown.output
    refused = CliRunner().invoke(app, ["ticket", "due", "set", ticket.id, "--after", PR, "--offset", "PT48H"])
    assert refused.exit_code == 1 and "uritime-urt is not installed" in refused.output


def test_cli_sets_confirms_and_shows(pf, ticket, monkeypatch):
    monkeypatch.chdir(pf.store.project_dir)
    due = ["ticket", "due"]
    first = CliRunner().invoke(app, [*due, "set", ticket.id, "--after", PR, "--offset", "PT48H"])
    assert first.exit_code == 0 and f"waiting for {PR}" in first.output
    at = ["--at", "2026-01-01T00:00:00Z", "--ref", PR, "--json"]
    confirmed = CliRunner().invoke(app, [*due, "confirm", ticket.id, *at])
    assert json.loads(confirmed.output)["due_at"] == "2026-01-03T00:00:00Z"
    assert "due since 2026-01-03T00:00:00Z" in CliRunner().invoke(app, [*due, "show", ticket.id]).output
