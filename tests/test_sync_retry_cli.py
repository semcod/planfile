"""Operator-visible retry state and explicit, bounded worker activation."""

import json
from unittest.mock import patch

import pytest
import typer
from typer.testing import CliRunner

from planfile import Planfile
from planfile.cli.groups.sync import register_sync_commands
from planfile.cli.groups.ticket import register_ticket_commands
from planfile.sync.retry import RetryQueue


def app():
    root = typer.Typer()
    register_sync_commands(root)
    register_ticket_commands(root)
    return root


def test_implicit_failure_is_visible_after_restart(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pf = Planfile(str(tmp_path))
    pf.store.init()
    (pf.store.base_dir / 'github.planfile.yaml').write_text(
        'integrations:\n  github:\n    repo: owner/repo\n'
    )
    with patch('planfile.cli.groups.ticket.commands._auto_sync',
               side_effect=RuntimeError('private-provider-token')):
        result = CliRunner().invoke(app(), ['ticket', 'create', 'Offline'])
    assert result.exit_code == 0
    shown = CliRunner().invoke(app(), ['ticket', 'show', 'PLF-001', '--format', 'json'])
    data = json.loads(shown.stdout)
    assert data['sync_retry'][0]['state'] == 'failed'
    assert data['sync_retry'][0]['last_error'] == 'RuntimeError'
    assert 'private-provider-token' not in shown.stdout
    assert data['status'] == 'open'
    with patch('planfile.cli.groups.sync.core._initialize_backend') as backend:
        status = CliRunner().invoke(app(), ['sync', 'retry', '--status'])
    assert status.exit_code == 0
    assert json.loads(status.stdout)['jobs'][0]['state'] == 'failed'
    backend.assert_not_called()


def test_no_sync_and_sync_dry_run_do_not_enqueue(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pf = Planfile(str(tmp_path))
    pf.store.init()
    (pf.store.base_dir / 'github.planfile.yaml').write_text(
        'integrations:\n  github:\n    repo: owner/repo\n'
    )
    with patch('planfile.cli.groups.ticket.commands._auto_sync'):
        runner = CliRunner()
        assert runner.invoke(app(), ['ticket', 'create', 'Local', '--no-sync']).exit_code == 0
        assert runner.invoke(app(), ['ticket', 'create', 'Preview', '--sync-dry-run']).exit_code == 0
    assert not RetryQueue(pf.store.base_dir).path.exists()


def test_worker_failure_exits_nonzero_and_batches_are_bounded(tmp_path):
    with patch('planfile.sync.retry.drain_retries', return_value={
        'planned': [], 'succeeded': [], 'failed': ['PLF-001'], 'refreshed': []
    }) as drain:
        result = CliRunner().invoke(app(), ['sync', 'retry', str(tmp_path), '--max-tickets', '3'])
    assert result.exit_code == 1
    assert drain.call_args.kwargs == {'max_tickets': 3, 'dry_run': False}


def test_dry_run_does_not_sleep_or_deliver(tmp_path):
    with patch('planfile.sync.retry.drain_retries', return_value={
        'planned': ['PLF-001'], 'succeeded': [], 'failed': [], 'refreshed': []
    }) as drain, patch('planfile.cli.groups.sync.commands.time.sleep') as sleep:
        result = CliRunner().invoke(app(), ['sync', 'retry', str(tmp_path), '--dry-run', '--cycles', '2'])
    assert result.exit_code == 0
    assert drain.call_count == 2
    assert all(call.kwargs['dry_run'] for call in drain.call_args_list)
    sleep.assert_not_called()


def test_scoped_cli_retry_preview_and_status(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pf = Planfile(str(tmp_path))
    first = pf.create_ticket('First completion', integration=['github'])
    second = pf.create_ticket('Other completion', integration=['github'])
    pf.update_ticket(first.id, status='done')
    pf.update_ticket(second.id, status='done')
    pf.configuration.set_many({
        'integrations.github.repo': 'owner/repo',
        'integrations.github.sync.enqueue_on_done': True,
    })
    runner = CliRunner()
    result = runner.invoke(app(), ['sync', 'retry', '--dry-run', '--ticket', first.id])
    assert result.exit_code == 0, result.stdout
    preview = json.loads(result.stdout)
    assert preview['planned'] == [first.id]
    assert preview['total_planned'] == 1
    assert not RetryQueue(pf.store.base_dir).path.exists()
    with patch('planfile.sync.retry.drain_retries', return_value={
        'planned': [], 'succeeded': [], 'failed': [], 'refreshed': []
    }) as worker:
        result = runner.invoke(app(), ['sync', 'retry', '--ticket', first.id, '--ticket', second.id])
    assert result.exit_code == 0
    assert worker.call_args.kwargs['ticket_ids'] == [first.id, second.id]
    queue = RetryQueue(pf.store.base_dir)
    queue.enqueue('owner/repo', first.id, pf.get_ticket(first.id).model_dump(mode='json'))
    queue.enqueue('owner/repo', second.id, pf.get_ticket(second.id).model_dump(mode='json'))
    result = runner.invoke(app(), ['sync', 'retry', '--status', '--ticket', first.id])
    assert result.exit_code == 0
    assert [job['ticket_id'] for job in json.loads(result.stdout)['jobs']] == [first.id]


@pytest.mark.parametrize('storage', ['yaml', 'sharded-yaml'])
def test_explicit_local_completion_survives_recovery_and_cancels_pending(tmp_path, monkeypatch, storage):
    monkeypatch.chdir(tmp_path)
    pf = Planfile(str(tmp_path))
    if storage == 'sharded-yaml':
        pf.store.migrate_to_sharded_yaml(shard_size=100)
    pf.configuration.set_many({
        'integrations.github.repo': 'owner/repo',
        'integrations.github.sync.enqueue_on_done': True,
    })
    ticket = pf.create_ticket('Offline-only completion', integration=['github'])
    queue = RetryQueue(pf.store.base_dir)
    queue.enqueue('owner/repo', ticket.id, ticket.model_dump(mode='json'))
    result = CliRunner().invoke(app(), ['ticket', 'update', ticket.id, '--status', 'done', '--no-sync'])
    assert result.exit_code == 0, (result.stdout, result.exception)
    assert Planfile(str(tmp_path)).get_ticket(ticket.id).status == 'done'
    assert queue.entries(ticket.id)[0]['state'] == 'cancelled'
    from planfile.sync.retry import drain_retries
    result = drain_retries(Planfile(str(tmp_path)), dry_run=True)
    assert ticket.id not in result['planned']
    result = drain_retries(Planfile(str(tmp_path)), deliver=lambda *a: (_ for _ in ()).throw(AssertionError('network')))
    assert not result['succeeded'] and not result['failed']
    assert queue.entries(ticket.id)[0]['state'] == 'cancelled'


def test_local_completion_without_queue_is_not_recovered_and_can_be_reenabled(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pf = Planfile(str(tmp_path))
    pf.configuration.set_many({
        'integrations.github.repo': 'owner/repo',
        'integrations.github.sync.enqueue_on_done': True,
    })
    ticket = pf.create_ticket('Local completion', integration=['github'])
    runner = CliRunner()
    result = runner.invoke(app(), ['ticket', 'update', ticket.id, '--status', 'done', '--no-sync'])
    assert result.exit_code == 0, (result.stdout, result.exception)
    queue = RetryQueue(pf.store.base_dir)
    assert not queue.path.exists()
    from planfile.sync.retry import drain_retries
    assert ticket.id not in drain_retries(Planfile(str(tmp_path)), dry_run=True)['planned']
    assert not queue.path.exists()
    with patch('planfile.cli.groups.ticket.commands._auto_sync') as send:
        result = runner.invoke(app(), ['ticket', 'update', ticket.id, '--note', 'Approved for synchronization', '--sync'])
    assert result.exit_code == 0, (result.stdout, result.exception)
    assert send.call_count == 1
    assert queue.entries(ticket.id)[0]['state'] == 'pending'


def test_local_decision_fences_previously_claimed_job(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pf = Planfile(str(tmp_path))
    pf.configuration.set_many({
        'integrations.github.repo': 'owner/repo',
        'integrations.github.sync.enqueue_on_done': True,
    })
    ticket = pf.create_ticket('Claimed completion', integration=['github'])
    queue = RetryQueue(pf.store.base_dir)
    queue.enqueue('owner/repo', ticket.id, ticket.model_dump(mode='json'))
    claimed = queue.claim()
    assert claimed is not None
    result = CliRunner().invoke(app(), ['ticket', 'update', ticket.id, '--status', 'done', '--no-sync'])
    assert result.exit_code == 0, (result.stdout, result.exception)
    assert not queue.finish(claimed)
    assert queue.entries(ticket.id)[0]['state'] == 'cancel_requested'
    with patch('planfile.cli.groups.ticket.commands._auto_sync'):
        result = CliRunner().invoke(app(), ['ticket', 'update', ticket.id, '--note', 'Approved', '--sync'])
    assert result.exit_code == 0, (result.stdout, result.exception)
    assert queue.entries(ticket.id)[0]['state'] == 'pending'
    assert not queue.cancel_claimed(claimed)
    assert queue.entries(ticket.id)[0]['state'] == 'pending'


def test_local_completion_survives_queue_cancellation_failure(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pf = Planfile(str(tmp_path))
    pf.configuration.set_many({
        'integrations.github.repo': 'owner/repo',
        'integrations.github.sync.enqueue_on_done': True,
    })
    ticket = pf.create_ticket('Cancel failure', integration=['github'])
    queue = RetryQueue(pf.store.base_dir)
    queue.enqueue('owner/repo', ticket.id, ticket.model_dump(mode='json'))
    with patch.object(RetryQueue, 'cancel_ticket', side_effect=OSError('private detail')):
        with pytest.warns(RuntimeWarning, match='sync_completion_enqueue_failed'):
            result = CliRunner().invoke(app(), ['ticket', 'update', ticket.id, '--status', 'done', '--no-sync'])
    assert result.exit_code == 0, (result.stdout, result.exception)
    assert queue.entries(ticket.id)[0]['state'] == 'pending'
    from planfile.sync.retry import drain_retries
    restarted = Planfile(str(tmp_path))
    assert ticket.id not in drain_retries(restarted, dry_run=True)['planned']
    result = drain_retries(restarted, deliver=lambda *a: pytest.fail('network'))
    assert result['cancelled'] == [ticket.id]
    assert queue.entries(ticket.id)[0]['state'] == 'cancelled'
    with patch('planfile.cli.groups.ticket.commands._auto_sync') as send:
        result = CliRunner().invoke(app(), ['ticket', 'update', ticket.id, '--note', 'Approved', '--sync'])
    assert result.exit_code == 0, (result.stdout, result.exception)
    assert send.call_count == 1
    assert queue.entries(ticket.id)[0]['state'] == 'pending'


def test_local_decision_after_worker_read_fences_before_delivery(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pf = Planfile(str(tmp_path))
    pf.configuration.set_many({
        'integrations.github.repo': 'owner/repo',
        'integrations.github.sync.enqueue_on_done': True,
    })
    ticket = pf.create_ticket('Decision races a worker', integration=['github'])
    queue = RetryQueue(pf.store.base_dir)
    queue.enqueue('owner/repo', ticket.id, ticket.model_dump(mode='json'))
    read_ticket = pf.get_ticket
    def stale_read(ticket_id, **kwargs):
        snapshot = read_ticket(ticket_id, **kwargs)
        changed = CliRunner().invoke(app(), ['ticket', 'update', ticket.id, '--status', 'done', '--no-sync'])
        assert changed.exit_code == 0, (changed.stdout, changed.exception)
        return snapshot
    from planfile.sync.retry import drain_retries
    with patch.object(pf, 'get_ticket', side_effect=stale_read):
        result = drain_retries(pf, recover_completions=False,
            deliver=lambda *a: (_ for _ in ()).throw(AssertionError('network')))
    assert result['refreshed'] == [ticket.id]
    assert not result['succeeded'] and not result['failed']
    assert queue.entries(ticket.id)[0]['state'] == 'cancel_requested'


def test_local_completion_cancels_job_after_github_route_removed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pf = Planfile(str(tmp_path))
    pf.configuration.set_many({
        'integrations.github.repo': 'owner/repo',
        'integrations.github.sync.enqueue_on_done': True,
    })
    ticket = pf.create_ticket('Removed route', integration=['github'])
    queue = RetryQueue(pf.store.base_dir)
    queue.enqueue('owner/repo', ticket.id, ticket.model_dump(mode='json'))
    pf.update_ticket(ticket.id, integration=[])
    result = CliRunner().invoke(app(), ['ticket', 'update', ticket.id, '--status', 'done', '--no-sync'])
    assert result.exit_code == 0, (result.stdout, result.exception)
    assert queue.entries(ticket.id)[0]['state'] == 'cancelled'


def test_no_recover_completions_flag_skips_done_history_scan(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    pf = Planfile(str(tmp_path))
    ticket = pf.create_ticket('Done history', integration=['github'])
    pf.update_ticket(ticket.id, status='done')
    pf.configuration.set_many({
        'integrations.github.repo': 'owner/repo',
        'integrations.github.sync.enqueue_on_done': True,
    })

    with patch('planfile.sync.retry.drain_retries', return_value={
        'planned': [], 'succeeded': [], 'failed': [], 'refreshed': []
    }) as drain:
        result = CliRunner().invoke(app(), ['sync', 'retry', '--no-recover-completions'])
    assert result.exit_code == 0
    assert drain.call_args.kwargs['recover_completions'] is False

    dry = CliRunner().invoke(app(), ['sync', 'retry', '--dry-run', '--no-recover-completions'])
    assert dry.exit_code == 0, dry.stdout
    assert json.loads(dry.stdout)['planned'] == []
    assert not RetryQueue(pf.store.base_dir).path.exists()
