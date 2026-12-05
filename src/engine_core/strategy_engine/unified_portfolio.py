"""Single-account shadow portfolio combining the three strategy signals."""
from dataclasses import asdict, dataclass

from .contracts import OrderIntent
from .ledger import _positive, _price

UNIFIED_PORTFOLIO_NAME = 'unified_ab50_dtcool0'
C6 = 'c6_300_ice_pos20_top5'
DT = 'dt_s3_seat_follow'
B1 = 'b1_dual_green'
PILLAR_SHORT_NAMES = {C6: '冰点', DT: '龙虎榜', B1: '双模绿灯'}


@dataclass(frozen=True)
class UnifiedPortfolioConfig:
    morning_cap: float = 0.50
    single_stock_cap: float = 0.20
    b1_bear_green_cap: float = 0.50
    b1_bull_cap: float = 1.00
    dt_cooldown: bool = True
    cost_bps: float = 20.0
    pillars: tuple[str, ...] = (C6, DT, B1)


def run_unified_intraday(snapshot, pillar_decisions, ledger, state, config=UnifiedPortfolioConfig()):
    state = {**state, 'position_pillars': dict(state.get('position_pillars', {}))}
    origins = state['position_pillars']
    def picks(name):
        decision = pillar_decisions.get(name, {})
        return list(decision.get('selection', {}).get('picks') or []) if decision.get('regime', {}).get('target_exposure', 0) > 0 else []
    c6 = picks(C6) if C6 in config.pillars else []
    dt = picks(DT) if DT in config.pillars else []
    cooled = bool(DT in config.pillars and dt and config.dt_cooldown and state.get('last_dt_signal_date') == snapshot.prior_trade_date)
    if DT in config.pillars and dt:
        state['last_dt_signal_date'] = snapshot.trade_date
    active_dt = [] if cooled else dt
    prev_eq = ledger.nav[-1]['equity'] if ledger.nav else ledger.initial_cash
    budget = min(ledger.cash, config.morning_cap * prev_eq)
    ccap = min(len(c6) * config.single_stock_cap, config.morning_cap) * prev_eq
    dcap = min(len(active_dt) * config.single_stock_cap, config.morning_cap) * prev_eq
    if c6 and active_dt:
        da = min(budget * .5, dcap)
        ca = min(budget - da, ccap)
        remainder = budget - ca - da
        extra = min(remainder, dcap - da)
        da += extra
        ca += min(remainder - extra, ccap - ca)
    else:
        ca, da = min(budget, ccap), min(budget, dcap)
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
                item = {'symbol': symbol, 'origin': origin, 'origin_short': PILLAR_SHORT_NAMES[origin], 'price': trade['price'], 'amount_yuan': amount_yuan, 'weight_pct': amount_yuan / equity_cap * 100, 'batch_id': trade['batch_id']}
                item.update({key: source[key] for key in ('ret_45', 'amt25_yuan') if key in source})
                evidence.append(item)
    buy(c6, ca, snapshot.quotes_093005 or {}, C6, prev_eq)
    buy(active_dt, da, snapshot.quotes_093005 or {}, DT, prev_eq)
    # Sell batches individually: identical symbols may belong to different pillars and quote times.
    for pos in list(ledger.positions):
        if pos.buy_date >= snapshot.trade_date:
            continue
        quotes = (snapshot.quotes_0945 if snapshot.quotes_094500 is None or (DT not in config.pillars and not snapshot.quotes_094500) else snapshot.quotes_094500) if origins.get(pos.batch_id) == DT else snapshot.quotes_0945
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
    b1 = pillar_decisions.get(B1, {}) if B1 in config.pillars else {}
    label = b1.get('regime', {}).get('label')
    target = config.b1_bull_cap if label == 'BULL' else config.b1_bear_green_cap if label == 'BEAR_GREEN' else 0.0
    b1_picks = list(b1.get('selection', {}).get('picks') or []) if target else []
    cur_eq = ledger.cash + sum(p.qty * p.cost_basis for p in ledger.positions)
    amount = min(ledger.cash, target * cur_eq, len(b1_picks) * config.single_stock_cap * cur_eq)
    buy(b1_picks, amount, snapshot.quotes_0945, B1, cur_eq)
    post_held = sum(p.qty * p.cost_basis for p in ledger.positions)
    post_eq = ledger.cash + post_held
    names = {}
    for decision in pillar_decisions.values():
        names.update(decision.get('stock_names', {}))
    selected = c6 + active_dt + b1_picks
    active_pillars = [name for name in config.pillars if any(e['origin'] == name for e in evidence)]
    decision = {'strategy': UNIFIED_PORTFOLIO_NAME, 'trade_date': snapshot.trade_date,
                'regime': {'label': 'UNIFIED_ACTIVE' if selected else 'UNIFIED_IDLE', 'target_exposure': min(1.0, post_held / post_eq) if post_eq else 0.0, 'max_single_weight': config.single_stock_cap, 'metrics': {'dt_cooled': cooled, 'active_pillars': active_pillars, 'morning_cap': config.morning_cap, 'single_stock_cap': config.single_stock_cap, 'b1_bear_green_cap': config.b1_bear_green_cap}, 'reasons': []},
                'selection': {'themes': [PILLAR_SHORT_NAMES[name] for name in active_pillars], 'picks': selected, 'funnel_counts': {'selected': len(selected)}, 'evidence': evidence},
                'intents': intents, 'execution': {'trades': trades, 'sell_lockups': lockups, 'rejected': rejected, 'equity_before_buys': prev_eq, 'cash': ledger.cash},
                'stock_names': names, 'positions': ledger.to_dict()['positions'], 'regime_raw': snapshot.regime_raw, 'source_metadata': snapshot.source_metadata}
    return decision, state
