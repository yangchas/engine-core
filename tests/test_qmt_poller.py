import threading

from engine_core.execution.event_poller import QMTEventPoller


def test_qmt_poller_stops_before_poll_when_requested():
    stop = threading.Event()
    stop.set()
    QMTEventPoller(None, None).run_forever(stop_event=stop)

import copy
import pytest
from engine_core.execution.order_store import QMTStateStore
from engine_core.execution.qmt_client import QMTUnavailableError, QMTValidationError

RID = '094545_20261221_b0'
CAPTURE = {'request_id': RID, 'order_id': '202612211033356695', 'account': '99035564', 'state': 'QUEUED', 'events': [
    {'type': 'accepted', 'order_id': '202612211033356695'}, {'type': 'queued', 'order_id': '202612211033356695'},
    {'type': 'order', 'code': '603083.SH', 'status': 56, 'quantity': 100, 'filled': 100, 'order_sysid': '249948', 'price': '103.04', 'date': '20261221', 'time': '10:33:36'},
    {'type': 'order', 'code': '002261.SZ', 'status': 56, 'quantity': 600, 'filled': 600, 'order_sysid': '249949', 'price': '26.66', 'date': '20261221', 'time': '10:33:36'},
    {'type': 'order', 'code': '300058.SZ', 'status': 56, 'quantity': 1400, 'filled': 1400, 'order_sysid': '249947', 'price': '12.42', 'date': '20261221', 'time': '10:33:36'},
    {'type': 'expired', 'order_id': '202612211033356695'}], 'export_available': True}
CAPTURE['broker_orders'] = copy.deepcopy(CAPTURE['events'][2:5])


def reserve(store, rid=RID):
    store.reserve_order({'request_id': rid, 'orders': [{'code': row['code'], 'command': '21001000'} for row in CAPTURE['broker_orders']]})


class Client:
    def __init__(self, store, responses):
        self.store, self.responses, self.calls = store, responses, []

    def events(self, after, wait):
        return {'events': [], 'next': after}

    def order_status(self, rid):
        assert not self.store.db.in_transaction
        self.calls.append(rid)
        response = self.responses[rid]
        if isinstance(response, Exception):
            raise response
        return response


def test_fallback_recovers_basket_without_moving_cursor():
    store = QMTStateStore(':memory:')
    reserve(store)
    store.apply_events_batch([], 50132472)
    client = Client(store, {RID: CAPTURE})
    poller = QMTEventPoller(client, store)
    poller.run_once()
    assert store.cursor() == 50132472
    assert store.db.execute('select status_code,outcome,order_id from order_requests').fetchone() == (56, 'filled', CAPTURE['order_id'])
    poller.run_once()
    assert client.calls == [RID]


def test_fallback_isolates_errors_and_bounds_requests():
    store = QMTStateStore(':memory:')
    for i in range(12):
        reserve(store, f'r{i:02}')
    responses = {f'r{i:02}': dict(CAPTURE, request_id=f'r{i:02}') for i in range(12)}
    responses['r00'] = QMTUnavailableError('unavailable')
    client = Client(store, responses)
    QMTEventPoller(client, store).run_once()
    assert len(client.calls) == 10
    assert store.db.execute("select count(*) from order_requests where outcome='filled'").fetchone()[0] == 9


@pytest.mark.parametrize('statuses,expected', [([56,57,56], (57,'rejected')), ([56,53,56], (53,'partially_canceled')), ([56,55,56], (55,None))])
def test_basket_status_never_marks_partial_filled(statuses, expected):
    store = QMTStateStore(':memory:')
    reserve(store)
    response = copy.deepcopy(CAPTURE)
    for row, status in zip(response['broker_orders'], statuses):
        row['status'] = status
    store.apply_order_status(RID, response)
    assert store.db.execute('select status_code,outcome from order_requests').fetchone() == expected


def test_closed_uncertain_and_invalid_status():
    store = QMTStateStore(':memory:')
    reserve(store)
    response = dict(CAPTURE, broker_orders=[], events=[{'type': 'expired'}])
    store.apply_order_status(RID, response)
    assert store.pending_order_requests() == []
    reserve(store, 'other')
    response = dict(CAPTURE, request_id='other', status_uncertain=True)
    store.apply_order_status('other', response)
    assert store.has_unresolved_reconcile()
    response = dict(CAPTURE, broker_orders=[{'status': 99}])
    with pytest.raises(QMTValidationError):
        store.apply_order_status(RID, response)


def test_fallback_alerts_rejection_and_uncertainty_once():
    store = QMTStateStore(':memory:')
    reserve(store)
    response = copy.deepcopy(CAPTURE)
    response['broker_orders'][0]['status'] = 57
    response['status_uncertain'] = True
    client = Client(store, {RID: response})
    alerts = []
    poller = QMTEventPoller(client, store)
    poller.run_once(alert_on_fail=True, on_alert=alerts.append)
    poller.run_once(alert_on_fail=True, on_alert=alerts.append)
    assert alerts == ['reconcile_required, status 57 rejection']
    assert client.calls == [RID]


def test_missing_basket_order_is_not_filled():
    store = QMTStateStore(':memory:')
    reserve(store)
    store.apply_order_status(RID, dict(CAPTURE, broker_orders=CAPTURE['broker_orders'][:2]))
    assert store.db.execute('select outcome from order_requests').fetchone() == (None,)
