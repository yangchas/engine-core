from datetime import datetime

from engine_core.execution.order_router import resolve_price_mode
from engine_core.strategy_engine.unified_portfolio import RouterV2PortfolioConfig


def test_qmt_router_sizing_defaults():
    config = RouterV2PortfolioConfig()
    assert (config.lkl_a_cap, config.lkl_b_cap, config.cyb_cap, config.cyb_single_cap,
            config.tld_cap, config.dt_cap, config.morning_cap, config.egc_cap,
            config.egc_single_cap) == (.50, .15, .25, .15, .35, .10, .65, .80, 1 / 3)


def test_qmt_auction_price_mode():
    assert resolve_price_mode(datetime(2026, 12, 11, 9, 24, 20)) == 4

import pytest

from engine_core.execution.order_router import QMTWindowClosedError, QMTExecutionRouter
from engine_core.execution.position_manager import to_qmt_code, OrderPlan, ExecutionIntent, build_order_plan
from engine_core.execution.order_store import QMTStateStore
from engine_core.execution.qmt_client import QMTReconcileRequiredError, QMTValidationError


def test_qmt_continuous_and_closed_windows():
    assert resolve_price_mode(datetime(2026, 12, 11, 9, 45, 45)) == 3
    with pytest.raises(QMTWindowClosedError):
        resolve_price_mode(datetime(2026, 12, 11, 9, 24, 55))


def test_qmt_board_veto():
    assert to_qmt_code('600157') == '600157.SH'
    assert to_qmt_code('300997') == '300997.SZ'
    with pytest.raises(QMTValidationError):
        to_qmt_code('688001')
    assert to_qmt_code('688001', allow_star=True) == '688001.SH'
    with pytest.raises(QMTValidationError):
        to_qmt_code('920001')


def test_order_plan_skips_non_stock_holdings_from_account_snapshot():
    positions = {'account': '99035564', 'positions': [
        {'code': '513310.SH', 'quantity': 0, 'available': 0},
        {'code': '002242.SZ', 'quantity': 1900, 'available': 0},
        {'code': '920001.BJ', 'quantity': 0, 'available': 0},
    ]}
    assets = {'account': '99035564', 'assets': {'available_cash': 500000.0, 'total_assets': 550000.0}}
    plan = build_order_plan([ExecutionIntent('BUY', '002242', target_weight=.1),
                             ExecutionIntent('SELL', '002242')], positions, assets, price_mode_buy=3)
    assert plan.buy_baskets == [[{'code': '002242.SZ', 'command': '23001100'}]]
    assert plan.sell_orders == []
    assert plan.skipped == [{'symbol': '002242', 'reason': 'NO_AVAILABLE_SHARES'}]


@pytest.mark.parametrize(('holdings', 'error'), [
    ([{'code': 'bad', 'available': 0}], 'invalid symbol'),
    ([{'code': '002242.SH', 'available': 0}], 'symbol exchange mismatch'),
    ([{'code': '002242.SZ', 'available': 0}, {'code': '002242', 'available': 0}], 'duplicate position'),
    ([{'code': '513310.SH', 'available': -1}], 'invalid available'),
    ([{'code': '920001.BJ', 'available': -1}], 'invalid available'),
])
def test_order_plan_rejects_invalid_holdings(holdings, error):
    positions = {'account': '99035564', 'positions': holdings}
    assets = {'account': '99035564', 'assets': {'available_cash': 500000.0, 'total_assets': 550000.0}}
    with pytest.raises(QMTValidationError, match=error):
        build_order_plan([], positions, assets, price_mode_buy=3)


def test_qmt_router_reconcile_lock():
    store = QMTStateStore(':memory:')
    class Client:
        def __init__(self):
            self.store = store
    store.apply_events_batch([{'event_id': 1, 'data': {'type': 'reconcile_required'}}], 1)
    with pytest.raises(QMTReconcileRequiredError):
        QMTExecutionRouter(Client(), store).execute_plan(OrderPlan(), trade_date='2026-12-11', clock_tag='092420')
    store.close()
