"""Single-account shadow portfolio combining the three strategy signals."""
from dataclasses import asdict, dataclass

from .contracts import OrderIntent
from .ledger import _positive, _price
from .engine import spec_by_name

UNIFIED_PORTFOLIO_NAME = 'unified_ab50_dtcool0'
C6 = 'c6_300_ice_pos20_top5'
DT = 'dt_s3_seat_follow'
B1 = 'b1_dual_green'
EGC45 = 'egc45_expectation_gap'
EGC45_EVO = 'egc45_evo_gated'
TFD45 = 'tfd45_trend_dip'
ROUTER_V1_0_NAME = 'router_v1_0_toolbox'
ROUTER_V1_1_NAME = 'router_v1_1_inertia'
ROUTER_V2_0_NAME = 'router_v2_0_sharp'
LKL_A = 'lkl_space_dragon'
LKL_B = 'lkl_first_break_rebound'
CYB_1B = 'cyb_20cm_space_1b'
TLD = 'tld_auction_lift'
ROUTER_PORTFOLIO_NAMES = (ROUTER_V1_0_NAME, ROUTER_V1_1_NAME, ROUTER_V2_0_NAME)
ALL_PORTFOLIO_NAMES = (UNIFIED_PORTFOLIO_NAME, *ROUTER_PORTFOLIO_NAMES)
PILLAR_SHORT_NAMES = {TFD45: '强趋势分歧', C6: '冰点', DT: '龙虎榜', B1: '双模绿灯', EGC45: '预期差双模', EGC45_EVO: '预期差门控', LKL_A: '换代真龙', LKL_B: '首断反核', CYB_1B: '创业板首板破局', TLD: '屠龙刀竞价'}


@dataclass(frozen=True)
class UnifiedPortfolioConfig:
    morning_cap: float = 0.50
    single_stock_cap: float = 0.20
    b1_bear_green_cap: float = 0.50
    b1_bull_cap: float = 1.00
    dt_cooldown: bool = True
    cost_bps: float = 20.0
    pillars: tuple[str, ...] = (C6, DT, B1)


def run_unified_intraday(snapshot, pillar_decisions, ledger, state, config=UnifiedPortfolioConfig(), *, drain_only=False):
    state = {**state, 'position_pillars': dict(state.get('position_pillars', {}))}
    origins = state['position_pillars']
    catalog = spec_by_name()
    def metadata(name):
        spec = catalog.get(name)
        sleeve = spec.portfolio_sleeve if spec else ('morning' if name in (C6, DT) else 'intraday')
        return (spec.short_name if spec and spec.short_name else PILLAR_SHORT_NAMES.get(name, name),
                sleeve, spec.buy_quotes_attr if spec else ('quotes_093005' if sleeve == 'morning' else 'quotes_0945'),
                spec.sell_quotes_attr if spec else ('quotes_094500' if name == DT else 'quotes_0945'),
                spec.supports_dt_cooldown if spec else name == DT)
    def picks(name):
        decision = pillar_decisions.get(name, {})
        return list(decision.get('selection', {}).get('picks') or []) if decision.get('regime', {}).get('target_exposure', 0) > 0 else []
    cooled = False
    firing = []
    for name in (() if drain_only else config.pillars):
        _, sleeve, _, _, uses_cooldown = metadata(name)
        if sleeve != 'morning':
            continue
        group = picks(name)
        if uses_cooldown and group:
            skip = bool(config.dt_cooldown and state.get('last_dt_signal_date') == snapshot.prior_trade_date)
            cooled = cooled or skip
            state['last_dt_signal_date'] = snapshot.trade_date
            if skip:
                group = []
        if group:
            firing.append((name, group))
    prev_eq = ledger.nav[-1]['equity'] if ledger.nav else ledger.initial_cash
    budget = min(ledger.cash, config.morning_cap * prev_eq)
    caps = [min(len(group) * config.single_stock_cap, config.morning_cap) * prev_eq for _, group in firing]
    allocations = [min(budget / len(firing), cap) for cap in caps] if firing else []
    remainder = budget - sum(allocations)
    for i, cap in enumerate(caps):
        extra = min(remainder, cap - allocations[i])
        allocations[i] += extra
        remainder -= extra
    trades, intents, evidence = [], [], []
    rejected = lockups = 0
    def buy(group, amount, quotes, origin, equity_cap):
        nonlocal rejected
        if not group or amount <= 0:
            return
        for pick in group:
            symbol = pick if isinstance(pick, str) else (pick['symbol'] if isinstance(pick, dict) else pick[0])
            held = sum(p.qty * p.cost_basis for p in ledger.positions if p.symbol == symbol)
            allocation = min(amount / len(group), max(0, config.single_stock_cap * equity_cap - held))
            if allocation <= 1e-6:
                continue
            # execute_intraday computes its own mark-to-market equity for weights.
            eq = ledger.cash
            for p in ledger.positions:
                q = quotes.get(p.symbol, {})
                px = q.get('px_milli')
                px = px / 1000 if px is not None else q.get('px')
                eq += p.qty * (px if _positive(px) else p.cost_basis)
            if eq <= 0:
                continue
            intent = OrderIntent('BUY', symbol, allocation / eq, reason=origin)
            intents.append(asdict(intent))
            result = ledger.execute_intraday(snapshot.trade_date, [intent], quotes)
            rejected += result['rejected']
            for trade in result['trades']:
                origins[trade['batch_id']] = origin
                trades.append(trade)
                source = next((e for e in pillar_decisions.get(origin, {}).get('selection', {}).get('evidence', []) if e.get('symbol') == symbol), {})
                amount_yuan = trade['qty'] * trade['price']
                item = {'symbol': symbol, 'origin': origin, 'origin_short': metadata(origin)[0], 'price': trade['price'], 'amount_yuan': amount_yuan, 'weight_pct': amount_yuan / equity_cap * 100, 'batch_id': trade['batch_id']}
                item.update({key: source[key] for key in ('ret_45', 'amt25_yuan') if key in source})
                evidence.append(item)
    selected = []
    for (name, group), amount in zip(firing, allocations):
        selected.extend(group)
        buy(group, amount, getattr(snapshot, metadata(name)[2], None) or {}, name, prev_eq)
    # Sell batches individually: identical symbols may belong to different pillars and quote times.
    for pos in list(ledger.positions):
        if pos.buy_date >= snapshot.trade_date:
            continue
        origin = origins.get(pos.batch_id)
        sell_attr = metadata(origin)[3]
        raw_q = getattr(snapshot, sell_attr, None)
        quotes = snapshot.quotes_0945 if sell_attr == 'quotes_0945' or not raw_q else raw_q
        quote = quotes.get(pos.symbol, {})
        px = _price(quote, 'bp')
        intents.append(asdict(OrderIntent('SELL', pos.symbol, reason='T1_SYNC_EXIT')))
        if not _positive(px) or not _positive(quote.get('bv1')):
            lockups += 1
            continue
        gross = pos.qty * px
        fee = gross * ledger.cost_bps / 20000
        ledger.cash += gross - fee
        ledger.positions.remove(pos)
        origins.pop(pos.batch_id, None)
        trades.append({'side': 'SELL', 'symbol': pos.symbol, 'qty': pos.qty, 'price': px, 'fee': fee, 'batch_id': pos.batch_id})
    ledger.sell_lockups += lockups
    for name in (() if drain_only else config.pillars):
        _, sleeve, buy_attr, _, _ = metadata(name)
        if sleeve != 'intraday':
            continue
        pillar = pillar_decisions.get(name, {})
        regime = pillar.get('regime', {})
        if name == B1:
            label = regime.get('label')
            target = config.b1_bull_cap if label == 'BULL' else config.b1_bear_green_cap if label == 'BEAR_GREEN' else 0.0
        else:
            target = min(config.b1_bull_cap, float(regime.get('target_exposure') or 0.0))
        group = list(pillar.get('selection', {}).get('picks') or []) if target > 0 else []
        selected.extend(group)
        cur_eq = ledger.cash + sum(p.qty * p.cost_basis for p in ledger.positions)
        amount = min(ledger.cash, target * cur_eq, len(group) * config.single_stock_cap * cur_eq)
        buy(group, amount, getattr(snapshot, buy_attr, None) or snapshot.quotes_0945, name, cur_eq)
    post_held = sum(p.qty * p.cost_basis for p in ledger.positions)
    post_eq = ledger.cash + post_held
    names = {}
    for decision in pillar_decisions.values():
        names.update(decision.get('stock_names', {}))
    active_pillars = [name for name in config.pillars if any(e['origin'] == name for e in evidence)]
    decision = {'strategy': UNIFIED_PORTFOLIO_NAME, 'trade_date': snapshot.trade_date,
                'regime': {'label': 'UNIFIED_DRAIN' if drain_only else ('UNIFIED_ACTIVE' if selected else 'UNIFIED_IDLE'), 'target_exposure': min(1.0, post_held / post_eq) if post_eq else 0.0, 'max_single_weight': config.single_stock_cap, 'metrics': {'dt_cooled': cooled, 'active_pillars': active_pillars, 'morning_cap': config.morning_cap, 'single_stock_cap': config.single_stock_cap, 'b1_bear_green_cap': config.b1_bear_green_cap}, 'reasons': ['DRAIN_SELL_ONLY'] if drain_only else []},
                'selection': {'themes': [metadata(name)[0] for name in active_pillars], 'picks': selected, 'funnel_counts': {'selected': len(selected)}, 'evidence': evidence},
                'intents': intents, 'execution': {'trades': trades, 'sell_lockups': lockups, 'rejected': rejected, 'equity_before_buys': prev_eq, 'cash': ledger.cash},
                'stock_names': names, 'positions': ledger.to_dict()['positions'], 'regime_raw': snapshot.regime_raw, 'source_metadata': snapshot.source_metadata}
    return decision, state


@dataclass(frozen=True)
class RouterV2PortfolioConfig:
    portfolio_name: str = ROUTER_V2_0_NAME
    cost_bps: float = 40.0
    lkl_a_cap: float = 0.50
    lkl_b_cap: float = 0.15
    cyb_cap: float = 0.25
    cyb_single_cap: float = 0.15
    tld_cap: float = 0.35
    dt_cap: float = 0.10
    morning_cap: float = 0.65
    egc_cap: float = 0.80
    egc_single_cap: float = 1.0 / 3.0
    tfd_cap: float = 0.20
    tfd_single_cap: float = 0.15
    intraday_cap: float = 0.80
    total_cap: float = 1.00
    pillars: tuple[str, ...] = (LKL_A, LKL_B, CYB_1B, TLD, DT, EGC45_EVO, TFD45)


def build_router_v2_auction_0924_decision(trade_date, router_cfg, lkl_payload, tld_payload):
    enabled, config = router_cfg[:2]
    intents, picks = [], []
    if enabled:
        for row in lkl_payload.get('space_held_status') or []:
            if row.get('sealed') is not True and row.get('symbol'):
                intents.append({'side': 'SELL', 'symbol': row['symbol'], 'reason': LKL_A})
        remaining = min(config.morning_cap, config.total_cap)
        seen = set()
        for name, cap, single in ((LKL_A, config.lkl_a_cap, 1.0), (LKL_B, config.lkl_b_cap, 1.0),
                                  (CYB_1B, config.cyb_cap, config.cyb_single_cap), (TLD, config.tld_cap, 1.0)):
            pillar = tld_payload if name == TLD else (lkl_payload.get('pillars') or {}).get(name, {})
            if name not in config.pillars or not pillar.get('enabled') or not pillar.get('gate_open'):
                continue
            if pillar.get('target_exposure', 1) <= 0:
                continue
            eligible = []
            for pick in pillar.get('picks') or []:
                symbol = pick if isinstance(pick, str) else pick.get('symbol') if isinstance(pick, dict) else pick[0]
                if symbol and symbol not in seen:
                    seen.add(symbol)
                    eligible.append((symbol, pick))
            if not eligible or remaining <= 0:
                continue
            weight = min(cap, remaining) / len(eligible)
            weight = min(weight, single)
            if weight <= 0:
                continue
            for symbol, pick in eligible:
                row = dict(pick) if isinstance(pick, dict) else {'symbol': symbol}
                if isinstance(pick, (list, tuple)) and len(pick) > 2:
                    row['price'] = pick[2]
                elif row.get('px_24') is not None:
                    row['price'] = row['px_24']
                row.update(origin=name, target_weight=weight)
                picks.append(row)
                intents.append({'side': 'BUY', 'symbol': symbol, 'target_weight': weight, 'reason': name})
                remaining -= weight
    exposure = sum(i['target_weight'] for i in intents if i['side'] == 'BUY')
    return {'trade_date': trade_date, 'strategy': ROUTER_V2_0_NAME, 'wave': 'auction_0924',
            'intents': intents, 'selection': {'picks': picks}, 'execution': {'trades': []},
            'regime': {'target_exposure': exposure}}


def run_router_v2_intraday(snapshot, pillar_decisions, ledger, state, config=RouterV2PortfolioConfig(), *, drain_only=False):
    state = {**state, 'position_pillars': dict(state.get('position_pillars', {}))}
    origins = state['position_pillars']
    trades, intents, evidence, selected = [], [], [], []
    rejected = lockups = 0
    catalog = spec_by_name()

    def buy(name, budget, single_cap, quotes, equity):
        nonlocal rejected
        decision = pillar_decisions.get(name) or {}
        regime = decision.get('regime') or {}
        if name not in config.pillars or not (regime.get('target_exposure') or 0) > 0:
            return 0.0
        seen = {p.symbol for p in ledger.positions}
        picks = []
        for pick in (decision.get('selection') or {}).get('picks') or []:
            symbol = pick if isinstance(pick, str) else pick['symbol'] if isinstance(pick, dict) else pick[0]
            if symbol not in seen:
                seen.add(symbol)
                picks.append((symbol, pick))
        if not picks or budget <= 0:
            return 0.0
        start = ledger.cash
        selected.extend(pick for _, pick in picks)
        for symbol, _ in picks:
            amount = min(budget / len(picks), single_cap, ledger.cash)
            mark = ledger.cash
            for pos in ledger.positions:
                q = quotes.get(pos.symbol, {})
                px = q.get('px_milli')
                px = px / 1000 if px is not None else q.get('px')
                mark += pos.qty * (px if _positive(px) else pos.cost_basis)
            if amount <= 1e-6 or mark <= 0:
                continue
            intent = OrderIntent('BUY', symbol, amount / mark, reason=name)
            intents.append(asdict(intent))
            result = ledger.execute_intraday(snapshot.trade_date, [intent], quotes)
            rejected += result['rejected']
            for trade in result['trades']:
                origins[trade['batch_id']] = name
                trades.append(trade)
                value = trade['qty'] * trade['price']
                evidence.append({'symbol': symbol, 'origin': name, 'origin_short': PILLAR_SHORT_NAMES[name], 'price': trade['price'], 'amount_yuan': value, 'weight_pct': value / equity * 100 if equity else 0, 'batch_id': trade['batch_id']})
        return start - ledger.cash

    held = sum(p.qty * p.cost_basis for p in ledger.positions)
    prev_eq = ledger.cash + held
    budget = max(0.0, min(config.morning_cap, config.total_cap) * prev_eq - held)
    if not drain_only:
        for name, cap, single, attr in ((LKL_A, config.lkl_a_cap, 1.0, 'quotes_0925_lkl'), (LKL_B, config.lkl_b_cap, 1.0, 'quotes_0925_lkl'), (CYB_1B, config.cyb_cap, config.cyb_single_cap, 'quotes_0925_cyb'), (TLD, config.tld_cap, 1.0, 'quotes_0925_tld'), (DT, config.dt_cap, 1.0, 'quotes_093005')):
            spent = buy(name, min(ledger.cash, budget, cap * prev_eq), single * prev_eq, getattr(snapshot, attr, None) or {}, prev_eq)
            budget = max(0.0, budget - spent)

    for pos in list(ledger.positions):
        if pos.buy_date >= snapshot.trade_date:
            continue
        origin = origins.get(pos.batch_id)
        if origin == LKL_A and (snapshot.lkl_meta or {}).get('held_prev_close_lu', {}).get(pos.symbol) is True:
            continue
        spec = catalog.get(origin)
        quotes = getattr(snapshot, spec.sell_quotes_attr, None) if spec else None
        quote = (quotes or snapshot.quotes_0945).get(pos.symbol, {})
        px = _price(quote, 'bp')
        intents.append(asdict(OrderIntent('SELL', pos.symbol, reason='T1_SYNC_EXIT')))
        if not _positive(px) or not _positive(quote.get('bv1')):
            lockups += 1
            continue
        gross = pos.qty * px
        fee = gross * ledger.cost_bps / 20000
        ledger.cash += gross - fee
        ledger.positions.remove(pos)
        origins.pop(pos.batch_id, None)
        trades.append({'side': 'SELL', 'symbol': pos.symbol, 'qty': pos.qty, 'price': px, 'fee': fee, 'batch_id': pos.batch_id})
    ledger.sell_lockups += lockups
    cur_eq = ledger.cash + sum(p.qty * p.cost_basis for p in ledger.positions)
    if not drain_only:
        for name, cap, single_cap in ((EGC45_EVO, config.egc_cap, config.egc_single_cap), (TFD45, config.tfd_cap, config.tfd_single_cap)):
            regime = (pillar_decisions.get(name) or {}).get('regime') or {}
            held = sum(p.qty * p.cost_basis for p in ledger.positions)
            intraday_held = sum(p.qty * p.cost_basis for p in ledger.positions if origins.get(p.batch_id) in (EGC45_EVO, TFD45))
            pillar_held = sum(p.qty * p.cost_basis for p in ledger.positions if origins.get(p.batch_id) == name)
            budget = max(0.0, min(ledger.cash, cap * cur_eq - pillar_held, config.intraday_cap * cur_eq - intraday_held, config.total_cap * cur_eq - held))
            single = min(single_cap, regime.get('max_single_weight', single_cap))
            buy(name, budget, single * cur_eq, getattr(snapshot, 'quotes_094545', None) or snapshot.quotes_0945, cur_eq)
    held = sum(p.qty * p.cost_basis for p in ledger.positions)
    post_eq = ledger.cash + held
    active = list(dict.fromkeys(e['origin'] for e in evidence))
    names = {}
    for d in pillar_decisions.values():
        names.update(d.get('stock_names', {}))
    positions = [{**p, 'origin': origins.get(p.get('batch_id')),
                  'held_prev_close_lu': bool((snapshot.lkl_meta or {}).get('held_prev_close_lu', {}).get(p.get('symbol')) is True)}
                 for p in ledger.to_dict()['positions']]
    decision = {'strategy': config.portfolio_name, 'trade_date': snapshot.trade_date,
                'regime': {'label': 'ROUTER_DRAIN' if drain_only else 'ROUTER_ACTIVE' if evidence else 'ROUTER_IDLE', 'target_exposure': min(1.0, held / post_eq) if post_eq else 0.0, 'max_single_weight': max(config.lkl_a_cap, config.egc_single_cap), 'metrics': {'active_pillars': active}, 'reasons': ['DRAIN_SELL_ONLY'] if drain_only else []},
                'selection': {'themes': [PILLAR_SHORT_NAMES[n] for n in active], 'picks': selected, 'funnel_counts': {'selected': len(selected)}, 'evidence': evidence},
                'intents': intents, 'execution': {'trades': trades, 'sell_lockups': lockups, 'rejected': rejected, 'equity_before_buys': prev_eq, 'cash': ledger.cash}, 'stock_names': names, 'positions': positions, 'regime_raw': snapshot.regime_raw, 'source_metadata': snapshot.source_metadata}
    return decision, state


@dataclass(frozen=True)
class RouterPortfolioConfig:
    portfolio_name: str = ROUTER_V1_0_NAME
    use_inertia: bool = False
    morning_cap: float = 0.50
    c6_cap: float = 0.50
    dt_cap: float = 0.25
    morning_single_cap: float = 0.20
    egc_cap: float = 0.80
    egc_single_cap: float = 1.0 / 3.0
    egc_retreat_cap: float = 0.40
    egc_retreat_single_cap: float = 0.20
    b1_solo_cap: float = 0.50
    b1_with_egc_cap: float = 0.30
    b1_single_cap: float = 0.10
    min_hp45_yi: float = 25.0
    max_div45: float = 3.5
    max_yhot_45: float = 5.0
    cost_bps: float = 20.0
    pillars: tuple[str, ...] = (C6, DT, B1, EGC45)


def run_router_intraday(snapshot, pillar_decisions, ledger, state, config=RouterPortfolioConfig(), *, evolution_summary=None, drain_only=False):
    state = {**state, 'position_pillars': dict(state.get('position_pillars', {}))}
    origins = state['position_pillars']
    latest = (evolution_summary or {}).get('latest') or {}
    if latest.get('trade_date') != snapshot.trade_date:
        latest = {}
    prev_inertia = latest.get('regime_inertia_prev') or state.get('last_inertia') or 'ROTATION_INERTIA'
    state['last_inertia'] = prev_inertia
    retreat = config.use_inertia and prev_inertia == 'RETREAT_INERTIA'
    catalog = spec_by_name()
    trades, intents, evidence, selected = [], [], [], []
    rejected = lockups = 0

    def picks(name):
        d = pillar_decisions.get(name) or {}
        return list((d.get('selection') or {}).get('picks') or []) if (d.get('regime') or {}).get('target_exposure', 0) > 0 else []

    def buy(group, budget, single_cap, quotes, origin, equity):
        nonlocal rejected
        seen = {p.symbol for p in ledger.positions}
        unique = []
        for pick in group:
            symbol = pick if isinstance(pick, str) else pick['symbol'] if isinstance(pick, dict) else pick[0]
            if symbol not in seen:
                unique.append((symbol, pick))
                seen.add(symbol)
        if not unique or budget <= 0:
            return 0.0
        start = ledger.cash
        selected.extend(pick for _, pick in unique)
        for symbol, pick in unique:
            amount = min(budget / len(unique), single_cap, ledger.cash)
            mark = ledger.cash
            for pos in ledger.positions:
                q = quotes.get(pos.symbol, {})
                px = q.get('px_milli')
                px = px / 1000 if px is not None else q.get('px')
                mark += pos.qty * (px if _positive(px) else pos.cost_basis)
            if amount <= 1e-6 or mark <= 0:
                continue
            intent = OrderIntent('BUY', symbol, amount / mark, reason=origin)
            intents.append(asdict(intent))
            result = ledger.execute_intraday(snapshot.trade_date, [intent], quotes)
            rejected += result['rejected']
            for trade in result['trades']:
                origins[trade['batch_id']] = origin
                trades.append(trade)
                value = trade['qty'] * trade['price']
                evidence.append({'symbol': symbol, 'origin': origin, 'origin_short': PILLAR_SHORT_NAMES.get(origin, origin), 'price': trade['price'], 'amount_yuan': value, 'weight_pct': value / equity * 100 if equity else 0, 'batch_id': trade['batch_id']})
        return start - ledger.cash

    prev_eq = ledger.nav[-1]['equity'] if ledger.nav else ledger.initial_cash
    if not drain_only:
        c6_spent = buy(picks(C6) if C6 in config.pillars else [], min(ledger.cash, config.c6_cap * prev_eq, config.morning_cap * prev_eq), config.morning_single_cap * prev_eq, getattr(snapshot, 'quotes_093005', None) or {}, C6, prev_eq)
        dt_cap = config.dt_cap * (0.5 if retreat else 1.0)
        buy(picks(DT) if DT in config.pillars else [], min(ledger.cash, dt_cap * prev_eq, max(0.0, config.morning_cap * prev_eq - c6_spent)), config.morning_single_cap * prev_eq, getattr(snapshot, 'quotes_093005', None) or {}, DT, prev_eq)

    for pos in list(ledger.positions):
        if pos.buy_date >= snapshot.trade_date:
            continue
        origin = origins.get(pos.batch_id)
        spec = catalog.get(origin)
        attr = spec.sell_quotes_attr if spec else ('quotes_094500' if origin == DT else 'quotes_0945')
        quotes = getattr(snapshot, attr, None) or snapshot.quotes_0945
        quote = quotes.get(pos.symbol, {})
        px = _price(quote, 'bp')
        intents.append(asdict(OrderIntent('SELL', pos.symbol, reason='T1_SYNC_EXIT')))
        if not _positive(px) or not _positive(quote.get('bv1')):
            lockups += 1
            continue
        gross = pos.qty * px
        fee = gross * ledger.cost_bps / 20000
        ledger.cash += gross - fee
        ledger.positions.remove(pos)
        origins.pop(pos.batch_id, None)
        trades.append({'side': 'SELL', 'symbol': pos.symbol, 'qty': pos.qty, 'price': px, 'fee': fee, 'batch_id': pos.batch_id})
    ledger.sell_lockups += lockups

    metrics = ((pillar_decisions.get(EGC45_EVO) or pillar_decisions.get(EGC45) or {}).get('regime') or {}).get('metrics') or {}
    def metric(name, alias=None):
        value = latest.get(name)
        if value is None:
            value = metrics.get(name)
        if value is None and alias:
            value = metrics.get(alias)
        return value
    hp45, div45, yhot = metric('hp_45_top5_net_yi'), metric('clean_div45', 'div45'), metric('yhot_top3_45')
    gate45 = hp45 is not None and hp45 >= config.min_hp45_yi and div45 is not None and div45 < config.max_div45
    yhot_pass = yhot is None or yhot <= config.max_yhot_45
    cur_eq = ledger.cash + sum(p.qty * p.cost_basis for p in ledger.positions)
    if not drain_only and gate45:
        egc_name = EGC45
        group = picks(EGC45) if EGC45 in config.pillars else []
        if not group:
            egc_name = EGC45_EVO
            group = picks(EGC45_EVO) if EGC45_EVO in config.pillars else []
        egc_bought = 0.0
        if yhot_pass:
            egc_bought = buy(group, min(ledger.cash, (config.egc_retreat_cap if retreat else config.egc_cap) * cur_eq), (config.egc_retreat_single_cap if retreat else config.egc_single_cap) * cur_eq, getattr(snapshot, 'quotes_094543', None) or getattr(snapshot, 'quotes_094545', None) or snapshot.quotes_0945, egc_name, cur_eq)
        if not retreat:
            buy(picks(B1) if B1 in config.pillars else [], min(ledger.cash, (config.b1_with_egc_cap if egc_bought else config.b1_solo_cap) * cur_eq), config.b1_single_cap * cur_eq, snapshot.quotes_0945, B1, cur_eq)

    held = sum(p.qty * p.cost_basis for p in ledger.positions)
    post_eq = ledger.cash + held
    active = list(dict.fromkeys(e['origin'] for e in evidence))
    names = {}
    for d in pillar_decisions.values():
        names.update(d.get('stock_names', {}))
    label = 'ROUTER_DRAIN' if drain_only else 'ROUTER_ACTIVE' if evidence else 'ROUTER_CASH_GATE' if not gate45 else 'ROUTER_IDLE'
    decision = {'strategy': config.portfolio_name, 'trade_date': snapshot.trade_date,
                'regime': {'label': label, 'target_exposure': min(1.0, held / post_eq) if post_eq else 0.0, 'max_single_weight': max(config.morning_single_cap, config.egc_single_cap, config.b1_single_cap), 'metrics': {'prev_inertia': prev_inertia, 'router_quadrant': latest.get('router_quadrant'), 'gate45': gate45, 'hp_45_top5_net_yi': hp45, 'clean_div45': div45, 'yhot_top3_45': yhot, 'active_pillars': active, 'use_inertia': config.use_inertia}, 'reasons': ['DRAIN_SELL_ONLY'] if drain_only else []},
                'selection': {'themes': [PILLAR_SHORT_NAMES.get(n, n) for n in active], 'picks': selected, 'funnel_counts': {'selected': len(selected)}, 'evidence': evidence},
                'intents': intents, 'execution': {'trades': trades, 'sell_lockups': lockups, 'rejected': rejected, 'equity_before_buys': prev_eq, 'cash': ledger.cash},
                'stock_names': names, 'positions': ledger.to_dict()['positions'], 'regime_raw': snapshot.regime_raw, 'source_metadata': snapshot.source_metadata}
    return decision, state
