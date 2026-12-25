import pytest

from engine_core.execution.qmt_client import validate_order_request, QMTValidationError


def test_rejects_invalid_basket_before_network():
    with pytest.raises(QMTValidationError):
        validate_order_request('test', [{'code': '600000.SH', 'command': '21000001'}, {'code': '600000.SH', 'command': '21000001'}])

import io
import json
import urllib.error

from engine_core.execution.qmt_client import QMTClient, QMTConflictError, QMTUnavailableError, QMTReconcileRequiredError
from engine_core.execution.order_store import QMTStateStore, parse_status


def order(command='21005000', code='600000.SH'):
    return {'code': code, 'command': command}


@pytest.mark.parametrize('rid,orders', [
    ('bad/id', [order()]), ('x', [order('21000000')]), ('x', [order('11000000')]),
    ('x', [order('31000001')]), ('x', [order('41000000', '000001.SZ')]),
    ('x', [order('21010001')]), ('x', [order('21005000'), order('24005000', '000001.SZ')]),
    ('x', [order('21006000'), order('21005000', '000001.SZ')]),
    ('x', [order('11000001'), order('21000001', '000001.SZ')]),
    ('x', [order('21000001')] * 9), ('x', [{'code': 'x' * 9000, 'command': '21000001'}]),
])
def test_validation(rid, orders):
    with pytest.raises(QMTValidationError):
        validate_order_request(rid, orders)


@pytest.mark.parametrize('method', ['positions', 'assets'])
def test_unavailable_and_redaction(method):
    def opener(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 503, 'secret-token', {}, io.BytesIO(b'secret-token'))
    client = QMTClient(token='secret-token', opener=opener)
    with pytest.raises(QMTUnavailableError) as error:
        getattr(client, method)()
    assert 'secret-token' not in str(error.value)
    assert error.value.__cause__ is None


def test_retries_conflicts_and_breaker(tmp_path):
    store = QMTStateStore(tmp_path / 'ledger.sqlite')
    calls = []
    def opener(req, timeout):
        calls.append(json.loads(req.data))
        if len(calls) == 3:
            raise urllib.error.HTTPError(req.full_url, 409, 'conflict', {}, io.BytesIO())
        return io.BytesIO(b'{"state":"QUEUED"}')
    client = QMTClient(token='token', store=store, opener=opener)
    client.submit_order('req', [order()])
    client.submit_order('req', [order()])
    assert calls[0] == calls[1]
    with pytest.raises(QMTConflictError):
        client.submit_order('req', [order('21004000')])
    assert len(calls) == 2
    with pytest.raises(QMTConflictError):
        client.submit_order('other', [order()])
    store.apply_events_batch([{'event_id': 1, 'request_id': 'req', 'data': {'type': 'reconcile_required'}}], 1)
    assert store.has_unresolved_reconcile()
    with pytest.raises(QMTReconcileRequiredError):
        client.submit_order('req', [order()])
    store.clear_reconcile('req')
    assert not store.has_unresolved_reconcile()
    store.close()


def test_events_atomic_deduplicated_and_persistent(tmp_path):
    path = tmp_path / 'ledger.sqlite'
    store = QMTStateStore(path)
    store.reserve_order(validate_order_request('req', [order()]))
    event = {'event_id': 1, 'request_id': 'req', 'data': {'type': 'submission_window_closed'}}
    store.apply_events_batch([event, event], 1)
    assert store.db.execute('select count(*) from processed_events').fetchone()[0] == 1
    assert store.db.execute('select state from order_requests').fetchone()[0] == 'submission_window_closed'
    with pytest.raises(QMTValidationError):
        store.apply_events_batch([{'event_id': 2, 'request_id': 'req', 'data': {'type': 'order', 'status': 99}}], 2)
    assert store.cursor() == 1
    assert store.db.execute('select count(*) from processed_events').fetchone()[0] == 1
    store.close()
    store = QMTStateStore(path)
    assert store.cursor() == 1
    store.close()


def test_unattributed_uncertainty_blocks_submissions(tmp_path):
    store = QMTStateStore(tmp_path / 'ledger.sqlite')
    store.apply_events_batch([{'event_id': 1, 'data': {'type': 'status_uncertain'}}], 1)
    assert store.has_unresolved_reconcile()
    with pytest.raises(QMTReconcileRequiredError):
        store.reserve_order(validate_order_request('req', [order()]))
    store.close()


@pytest.mark.parametrize('code,outcome', [(49,None),(50,None),(51,None),(52,None),(53,'partially_canceled'),(54,'canceled'),(55,None),(56,'filled'),(57,'rejected')])
def test_status(code, outcome, tmp_path):
    store = QMTStateStore(tmp_path / 'ledger.sqlite')
    store.reserve_order(validate_order_request('req', [order()]))
    store.apply_events_batch([{'event_id': 1, 'request_id': 'req', 'data': {'type': 'order', 'status': code, 'order_sysid': 'id'}}], 1)
    assert parse_status(code) == (code, outcome)
    assert store.db.execute('select status_code,outcome,order_sysid from order_requests').fetchone() == (code, outcome, 'id')
    store.close()

from engine_core.execution.position_manager import ExecutionIntent, build_order_plan


def _plan_buys(weights_prices, *, cash, total, **kwargs):
    intents = [ExecutionIntent('BUY', symbol, target_weight=weight, price_hint=price)
               for symbol, weight, price in weights_prices]
    return build_order_plan(intents, {'account': 'test', 'positions': []},
                            {'account': 'test', 'assets': {'available_cash': cash, 'total_assets': total}},
                            price_mode_buy=3, **kwargs)


def _buy_amounts(plan, cash):
    return {order['code']: int(order['command'][-5:]) * cash / 10000
            for basket in plan.buy_baskets for order in basket}


def test_redistributes_after_expensive_lot_is_dropped():
    plan = _plan_buys([('300308', .2667, 375.23), ('600010', .2667, 1.90),
                       ('300502', .2667, 161.15)], cash=44233, total=58284)
    amounts = _buy_amounts(plan, 44233)
    assert {s['symbol']: s['reason'] for s in plan.skipped}['300308'] == 'INSUFFICIENT_FOR_1_LOT'
    assert set(amounts) == {'600010.SH', '300502.SZ'}
    assert amounts['300502.SZ'] >= 161.15 * 100 * 1.02
    assert max(amounts.values()) <= 58284 * .5
    assert sum(amounts.values()) <= min(44233, plan.summary['requested_buy_cash'])


def test_small_shortfall_bumps_within_original_budget():
    plan = _plan_buys([('600010', .5, 1.90), ('300502', .5, 50)],
                      cash=10000, total=10000, max_single_weight=.6)
    amounts = _buy_amounts(plan, 10000)
    assert amounts['300502.SZ'] >= 5100
    assert sum(amounts.values()) <= 10000
    assert max(amounts.values()) <= 6000


@pytest.mark.parametrize('rows', [[('600010', .2, 1.90)],
                                  [('600010', .2, 1.90), ('300502', .2, 10)]])
def test_underexposed_plan_is_not_scaled_up(rows):
    plan = _plan_buys(rows, cash=10000, total=10000)
    assert sum(_buy_amounts(plan, 10000).values()) <= sum(row[1] for row in rows) * 10000


def test_invalid_lot_bump_tolerance():
    with pytest.raises(QMTValidationError):
        _plan_buys([], cash=10000, total=10000, lot_bump_tolerance=.99)
