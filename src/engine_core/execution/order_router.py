"""Fail-closed routing of position plans to the QMT gateway."""
from datetime import datetime, time
from threading import RLock

from .position_manager import ExecutionIntent
from .qmt_client import QMTError, QMTReconcileRequiredError, QMTValidationError, validate_order_request


class QMTWindowClosedError(QMTError):
    pass


def resolve_price_mode(clock_dt: datetime, explicit_mode: int | None = None) -> int:
    t = clock_dt.time()
    if time(9, 15) <= t < time(9, 24, 55):
        if explicit_mode not in (None, 4):
            raise QMTValidationError('auction requires mode 4')
        return 4
    if time(9, 30) <= t <= time(11, 30) or time(13) <= t <= time(15):
        if explicit_mode not in (None, 1, 2, 3):
            raise QMTValidationError('invalid continuous mode')
        return explicit_mode or 3
    raise QMTWindowClosedError('outside trading windows')


class QMTExecutionRouter:
    _submission_lock = RLock()
    def __init__(self, client, store, *, expected_account=None):
        self.client, self.store, self.expected_account = client, store, expected_account
        if client.store is not store:
            raise QMTValidationError('client and router must share the store')

    def execute_plan(self, plan, *, trade_date, clock_tag, live_arm=False, allow_outside_hours=False, now=None):
        if self.store.has_unresolved_reconcile():
            raise QMTReconcileRequiredError('unresolved reconciliation')
        positions, assets = self.client.positions(), self.client.assets()
        account = positions.get('account')
        if not account or account != assets.get('account') or account != plan.summary.get('account') or (self.expected_account is not None and account != self.expected_account):
            raise QMTValidationError('account mismatch')
        current = now or datetime.now()
        try:
            mode = resolve_price_mode(current)
        except QMTWindowClosedError:
            if not allow_outside_hours:
                raise
            mode = None
        payloads = []
        for label, groups in (('s', [[order] for order in plan.sell_orders]), ('b', plan.buy_baskets)):
            for i, orders in enumerate(groups):
                for order in orders:
                    order_mode = int(order['command'][1])
                    if mode == 4 and order_mode != 4 or mode == 3 and order_mode not in (1, 2, 3):
                        raise QMTValidationError('order price mode does not match trading window')
                payloads.append(validate_order_request(f"{clock_tag}_{trade_date.replace('-', '')}_{label}{i}", orders))
        result = {'dry_run': not live_arm, 'payloads': payloads}
        if live_arm:
            result['responses'] = []
            for payload in payloads:
                with self._submission_lock:
                    if self.store.has_unresolved_reconcile():
                        raise QMTReconcileRequiredError('unresolved reconciliation')
                    if len(plan.buy_baskets) > 1 and payload['request_id'].rsplit('_', 1)[-1].startswith('b') and payload['request_id'].rsplit('_', 1)[-1] != 'b0':
                        refreshed = self.client.assets()
                        if refreshed.get('account') != account:
                            raise QMTValidationError('account mismatch')
                    result['responses'].append(self.client.submit_order(payload['request_id'], payload['orders']))
        return result


AUCTION_PILLARS = frozenset(('lkl_space_dragon', 'lkl_first_break_rebound', 'cyb_20cm_space_1b', 'tld_auction_lift'))


def intents_from_router_decision(decision: dict, *, wave: str = 'all') -> list[ExecutionIntent]:
    if wave not in ('all', 'auction', 'intraday'):
        raise QMTValidationError('invalid wave')
    execution = decision.get('execution') or {}
    trades = execution.get('trades') or []
    results, sold = [], set()
    for item in [*(decision.get('intents') or []), *trades]:
        if item.get('side') == 'SELL' and item.get('symbol') not in sold:
            sold.add(item['symbol'])
            results.append(ExecutionIntent('SELL', item['symbol'], reason=item.get('reason', '')))
    picks = (decision.get('selection') or {}).get('picks') or []
    exposure = (decision.get('regime') or {}).get('target_exposure', 0)
    equity = execution.get('equity_before_buys')
    origins = {item.get('symbol'): item.get('reason') or item.get('origin', '')
               for item in decision.get('intents') or [] if item.get('side') == 'BUY'}
    buys = (decision.get('intents') or []) if decision.get('wave') == 'auction_0924' else trades
    for trade in buys:
        if trade.get('side') != 'BUY':
            continue
        origin = trade.get('reason') or trade.get('origin') or origins.get(trade.get('symbol'), '')
        auction = any(value in AUCTION_PILLARS for value in (trade.get('reason'), trade.get('origin'), origins.get(trade.get('symbol'))))
        if wave == 'intraday' and auction:
            continue
        if wave == 'auction' and decision.get('wave') != 'auction_0924' and not auction:
            continue
        if trade.get('target_weight') is not None:
            weight = trade['target_weight']
        elif equity and trade.get('qty') is not None and trade.get('price') is not None:
            weight = trade['qty'] * trade['price'] / equity
        elif picks:
            weight = exposure / len(picks)
        else:
            raise QMTValidationError('cannot determine buy weight')
        results.append(ExecutionIntent('BUY', trade['symbol'], weight, origin, price_hint=trade.get('price')))
    return results
