"""Build bounded QMT orders from account snapshots; never performs I/O."""
from dataclasses import dataclass, field
import math
import re
from typing import Literal

from .qmt_client import QMTValidationError


def to_qmt_code(symbol: str, *, allow_star: bool = False) -> str:
    if not isinstance(symbol, str) or not re.fullmatch(r'[0-9]{6}(?:\.(?:SH|SZ))?', symbol, re.ASCII):
        raise QMTValidationError('invalid symbol')
    number = symbol[:6]
    if number.startswith(('688', '689')) and not allow_star:
        raise QMTValidationError('STAR board not allowed')
    if number.startswith(('600', '601', '603', '605', '688', '689')):
        suffix = 'SH'
    elif number.startswith(('000', '001', '002', '003', '300', '301')):
        suffix = 'SZ'
    else:
        raise QMTValidationError('unsupported board')
    code = number + '.' + suffix
    if len(symbol) > 6 and symbol != code:
        raise QMTValidationError('symbol exchange mismatch')
    return code


@dataclass(frozen=True)
class ExecutionIntent:
    side: Literal['BUY', 'SELL']
    symbol: str
    target_weight: float = 0.0
    reason: str = ''
    price_mode: int | None = None
    price_hint: float | None = None


@dataclass
class OrderPlan:
    sell_orders: list = field(default_factory=list)
    buy_baskets: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    summary: dict = field(default_factory=dict)


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise QMTValidationError('invalid ' + name)
    return float(value)


def build_order_plan(intents, positions_resp, assets_resp, *, price_mode_buy: int, price_mode_sell: int = 3, max_single_weight: float = .50, max_total_exposure: float = 1.0, max_basket_size: int = 8, max_buys_per_day: int = 3, min_order_cash: float = 100.0, price_hints: dict[str, float] | None = None, lot_bump_tolerance: float = 1.15):
    if price_mode_buy not in (1, 2, 3, 4) or price_mode_sell not in (1, 2, 3, 4):
        raise QMTValidationError('invalid price mode')
    if not 1 <= max_basket_size <= 8 or not 0 <= max_single_weight <= 1 or not 0 <= max_total_exposure <= 1:
        raise QMTValidationError('invalid limits')
    if isinstance(max_buys_per_day, bool) or not isinstance(max_buys_per_day, int) or max_buys_per_day < 0:
        raise QMTValidationError('invalid max_buys_per_day')
    min_order_cash = _number(min_order_cash, 'min_order_cash')
    lot_bump_tolerance = _number(lot_bump_tolerance, 'lot_bump_tolerance')
    if lot_bump_tolerance < 1:
        raise QMTValidationError('invalid lot_bump_tolerance')
    try:
        if not positions_resp['account'] or positions_resp['account'] != assets_resp['account']:
            raise QMTValidationError('account mismatch')
        positions = positions_resp['positions']
        if not isinstance(positions, list):
            raise QMTValidationError('invalid positions')
        assets = assets_resp['assets']
        cash = _number(assets['available_cash'], 'available_cash')
        total = _number(assets['total_assets'], 'total_assets')
        available = {}
        for position in positions:
            symbol = position['code']
            if isinstance(symbol, str) and re.fullmatch(r'[0-9]{6}\.BJ', symbol, re.ASCII):
                _number(position['available'], 'available')
                continue
            try:
                code = to_qmt_code(symbol, allow_star=True)
            except QMTValidationError as exc:
                if str(exc) != 'unsupported board':
                    raise
                _number(position['available'], 'available')
                continue
            if code in available:
                raise QMTValidationError('duplicate position')
            available[code] = _number(position['available'], 'available')
    except (KeyError, TypeError):
        raise QMTValidationError('incomplete account snapshot') from None
    plan, candidates, seen = OrderPlan(), [], set()
    for intent in intents:
        if intent.side not in ('BUY', 'SELL'):
            raise QMTValidationError('invalid side')
        try:
            code = to_qmt_code(intent.symbol)
        except QMTValidationError:
            plan.skipped.append({'symbol': intent.symbol, 'reason': 'BOARD_VETO'})
            continue
        if (intent.side, code) in seen:
            raise QMTValidationError('duplicate intent')
        seen.add((intent.side, code))
        mode = intent.price_mode if intent.price_mode is not None else (price_mode_buy if intent.side == 'BUY' else price_mode_sell)
        if mode not in (1, 2, 3, 4):
            raise QMTValidationError('invalid price mode')
        if intent.side == 'SELL':
            if available.get(code, 0) > 0:
                plan.sell_orders.append({'code': code, 'command': f'3{mode}000000'})
            else:
                plan.skipped.append({'symbol': intent.symbol, 'reason': 'NO_AVAILABLE_SHARES'})
        else:
            weight = min(_number(intent.target_weight, 'target_weight'), max_single_weight)
            hint = None if intent.price_hint is None else _number(intent.price_hint, 'price_hint')
            if hint == 0:
                raise QMTValidationError('invalid price_hint')
            if price_hints is not None:
                supplied = price_hints.get(intent.symbol, price_hints.get(code))
                if supplied is not None:
                    hint = _number(supplied, 'price_hint') or None
            candidates.append((intent, code, mode, weight * total, hint))
    candidates.sort(key=lambda item: item[0].target_weight, reverse=True)
    for intent, *_ in candidates[max_buys_per_day:]:
        plan.skipped.append({'symbol': intent.symbol, 'reason': 'MAX_BUYS_CAP'})
    candidates = candidates[:max_buys_per_day]
    requested = sum(item[3] for item in candidates)
    limit = min(cash, max_total_exposure * total)
    scale = min(1.0, limit / requested) if requested else 0
    single_cap = min(cash, max_single_weight * total)
    budget = min(limit, requested)
    remaining = candidates[:]
    buys = []
    while remaining and cash:
        # Water-fill the original requested budget, capped per stock.
        allocations = [0.0] * len(remaining)
        active = list(range(len(remaining)))
        left = budget
        while active:
            weight_sum = sum(remaining[i][3] for i in active)
            if not weight_sum:
                break
            capped = [i for i in active if left * remaining[i][3] / weight_sum > single_cap]
            if not capped:
                for i in active:
                    allocations[i] = left * remaining[i][3] / weight_sum
                break
            for i in capped:
                allocations[i] = single_cap
                left -= single_cap
                active.remove(i)
        bps = [math.floor(amount / cash * 10000) for amount in allocations]
        cap_bps = math.floor(single_cap / cash * 10000)
        budget_bps = math.floor(budget / cash * 10000)
        minimum = []
        failures = []
        impossible = []
        for i, (intent, code, mode, _, hint) in enumerate(remaining):
            est_cash = bps[i] * cash / 10000
            lot_cost = hint * 100 * 1.02 if hint is not None else 0
            min_bps = max(1, math.ceil(min_order_cash / cash * 10000),
                          math.ceil(lot_cost / cash * 10000))
            minimum.append(min_bps)
            if lot_cost > single_cap or min_bps > cap_bps and lot_cost:
                impossible.append((i, 'INSUFFICIENT_FOR_1_LOT'))
            elif bps[i] < 1 or est_cash < min_order_cash:
                failures.append((i, 'BELOW_MIN_CASH'))
            elif est_cash < lot_cost and lot_cost > est_cash * lot_bump_tolerance:
                failures.append((i, 'INSUFFICIENT_FOR_1_LOT'))
        if impossible or failures:
            i, reason = (impossible or failures)[-1]
            plan.skipped.append({'symbol': remaining[i][0].symbol, 'reason': reason})
            remaining.pop(i)
            continue
        deficits = sum(max(0, minimum[i] - bps[i]) for i in range(len(bps)))
        surplus = budget_bps - sum(bps) + sum(max(0, bps[i] - minimum[i]) for i in range(len(bps)))
        if deficits > surplus:
            i = next(i for i in range(len(bps) - 1, -1, -1) if bps[i] < minimum[i])
            plan.skipped.append({'symbol': remaining[i][0].symbol, 'reason': 'INSUFFICIENT_FOR_1_LOT'})
            remaining.pop(i)
            continue
        for i in range(len(bps)):
            bps[i] = max(bps[i], minimum[i])
        excess = max(0, sum(bps) - budget_bps)
        for i in range(len(bps) - 1, -1, -1):
            reduction = min(excess, bps[i] - minimum[i])
            bps[i] -= reduction
            excess -= reduction
        buys = [{'code': code, 'command': f'2{mode}0{bps[i]:05d}'}
                for i, (_, code, mode, _, _) in enumerate(remaining)]
        break
    # A basket cannot mix auction and continuous modes.
    for order in buys:
        if not plan.buy_baskets or len(plan.buy_baskets[-1]) >= max_basket_size or ((order['command'][1] == '4') != (plan.buy_baskets[-1][0]['command'][1] == '4')):
            plan.buy_baskets.append([])
        plan.buy_baskets[-1].append(order)
    plan.summary = {'account': assets_resp['account'], 'available_cash': cash, 'total_assets': total, 'requested_buy_cash': requested, 'buy_scale': scale}
    return plan
