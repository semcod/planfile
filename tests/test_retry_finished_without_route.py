"""A retry ends when its finished ticket no longer has a GitHub route."""

import pytest

from planfile import Planfile
from planfile.sync.retry import RetryQueue, drain_retries


@pytest.fixture
def context(tmp_path):
    pf = Planfile(str(tmp_path))
    pf.configuration.set_many({'integrations.github.repo': 'owner/repo'})
    return pf, RetryQueue(pf.store.base_dir)


def unrouted_job(pf, queue, status):
    ticket = pf.create_ticket('Unrouted', integration=['github'])
    queue.enqueue('owner/repo', ticket.id, ticket.model_dump(mode='json'))
    return pf.update_ticket(ticket.id, status=status, integration=[])


@pytest.mark.parametrize('status', ['done', 'canceled'])
def test_finished_ticket_without_route_leaves_the_queue(context, status):
    pf, queue = context
    ticket = unrouted_job(pf, queue, status)
    result = drain_retries(pf, deliver=lambda *_: pytest.fail('nothing can be published'))
    assert result['cancelled'] == [ticket.id]
    assert result['failed'] == []
    assert queue.entries(ticket.id)[0]['state'] == 'cancelled'
    assert drain_retries(pf)['failed'] == []
    assert pf.get_ticket(ticket.id).status == status


@pytest.mark.parametrize('status', ['open', 'blocked'])
def test_unfinished_ticket_without_route_still_reports_the_missing_route(context, status):
    pf, queue = context
    ticket = unrouted_job(pf, queue, status)
    result = drain_retries(pf, deliver=lambda *_: pytest.fail('nothing can be published'))
    assert result['failed'] == [ticket.id]
    assert queue.entries(ticket.id)[0]['state'] == 'failed'


def test_later_route_can_queue_the_finished_ticket_again(context):
    pf, queue = context
    ticket = unrouted_job(pf, queue, 'done')
    drain_retries(pf)
    routed = pf.update_ticket(ticket.id, integration=['github'])
    queue.enqueue('owner/repo', ticket.id, routed.model_dump(mode='json'))
    assert queue.entries(ticket.id)[0]['state'] == 'pending'
