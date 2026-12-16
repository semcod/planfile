"""Operator-visible retry state and explicit, bounded worker activation."""

import json
from unittest.mock import patch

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
