"""Regression checks using the recorded C1839 auction observations."""
import csv
from pathlib import Path
from types import SimpleNamespace

from engine_core.strategy_engine.selector import TldAuctionLiftSelector


def test_tld_v5_spec_disables_conflict_switch():
    from engine_core.strategy_engine.engine import spec_by_name

    spec = spec_by_name()['tld_auction_lift']
    assert spec.regime.__class__.__name__ == 'TldPoolTraumaRegime'
    assert spec.conflict_switch_sell_quotes_attr is None
    assert spec.conflict_switch_buy_quotes_attr is None
    assert spec.buy_before_sell and not spec.enabled


def test_real_v5_pool_trauma_133_day_replay():
    from collections import defaultdict
    from engine_core.strategy_engine.contracts import MarketSnapshot
    from engine_core.strategy_engine.engine import StrategyEngine, spec_by_name
    from engine_core.strategy_engine.ledger import SingleAccountLedger
    from engine_core.strategy_engine.regime import evaluate_tld_trauma_state

    root = Path('/home/exedev/fw/evidence')
    with (root / 'C1855/tld_longspan_candidates.csv').open(encoding='utf-8', newline='') as stream:
        raw = list(csv.DictReader(stream))
    with (root / 'C1859/pure_t1_pool_counts.csv').open(encoding='utf-8', newline='') as stream:
        pool = {r['date']: int(r['pure_t1_pool_count']) for r in csv.DictReader(stream)}
    assert len(pool) == 133
    groups, by_entry = defaultdict(list), {}
    num = lambda r, k: float(r[k]) if r[k] else None
    for r in raw:
        if not all(r[k] for k in ('px_20', 'px_24', 'chg_24', 'd_chg_20_24', 'pct2', 'amount2', 'pct1', 'dde_ratio', 'close1', 'limit_pct')):
            continue
        c = {'symbol': r['symbol'], 'name': r['name'], 'px_24': num(r, 'px_24'), 'close_t1': num(r, 'close1'),
             'limit_pct': num(r, 'limit_pct'), 'pct_chg_t2': num(r, 'pct2'), 'amt_t2_yi': num(r, 'amount2') / 1e8,
             'pct_chg_t1': num(r, 'pct1'), 'dde_ratio_t1': num(r, 'dde_ratio'), 'd_chg_20_24': num(r, 'd_chg_20_24'),
             'chg_24': num(r, 'chg_24'), 'sig24_buyable': int(num(r, 'px_24') > 0)}
        groups[r['date']].append(c)
        by_entry[(r['date'], r['symbol'])] = r
    # Preserve the historical three-pick replay contract independently of today's default.
    from dataclasses import replace
    spec = replace(spec_by_name()['tld_auction_lift'], selector=TldAuctionLiftSelector(max_picks=3))
    shadow, live, events = SingleAccountLedger(1_000_000, 40), SingleAccountLedger(1_000_000, 40), []
    timeline = sorted(set(pool) | {r['exit_date'] for r in raw if r['exit_date']})
    sells = []
    for day in timeline:
        rows = groups.get(day, [])
        q25, q45 = {}, {}
        for c in rows:
            r = by_entry[(day, c['symbol'])]
            px = num(r, 'px_25')
            limit = round(num(r, 'base_close') * (1 + c['limit_pct'] / 100) + 1e-9, 2)
            if px and px < limit - .011 and px <= min(limit, round(c['px_24'] * 1.03, 4)) + 1e-10:
                q25[c['symbol']] = {'ap1': px, 'av1': 1, 'px': px}
        for pos in (*shadow.positions, *live.positions):
            r = by_entry[(pos.buy_date, pos.symbol)]
            if r['exit_date'] != day:
                continue
            close = num(r, 'exit_close')
            base = num(r, 'exit_pre_close') or num(r, 'close')
            floor = round(base * (1 - num(r, 'limit_pct') / 100) + 1e-9, 2)
            px = num(r, 'exit_45')
            if px is None or px <= floor + .011:
                px = min(px, close) if px is not None and close is not None and close > 0 else close
            if px:
                q45[pos.symbol] = {'bp1': px, 'bv1': 1}
        state, _ = evaluate_tld_trauma_state(events, day)
        def snap(trauma):
            return MarketSnapshot(day, '1900-01-01', day + 'T09:45:00', {}, (), (), {}, quotes_094500=q45,
                                  quotes_0925_tld=q25, tld_auction_candidates=rows,
                                  tld_meta={'pool_count': pool.get(day, 0), 'trauma_state': trauma})
        positions = {p.batch_id: p for p in shadow.positions}
        sh = StrategyEngine(spec, shadow).run_intraday(snap('ON'))
        grouped = defaultdict(lambda: [0., 0.])
        for t in sh['execution']['trades']:
            if t['side'] == 'SELL':
                p = positions[t['batch_id']]
                grouped[p.buy_date][0] += p.qty * p.cost_basis * 1.002
                grouped[p.buy_date][1] += t['qty'] * t['price'] - t['fee']
        events.extend({'entry_date': entry, 'exit_date': day, 'day_ret_pct': 100 * (proceeds / cost - 1)}
                      for entry, (cost, proceeds) in grouped.items())
        result = StrategyEngine(spec, live).run_intraday(snap(state))
        sells.extend(t for t in result['execution']['trades'] if t['side'] == 'SELL')
        assert shadow.cash >= 0 and live.cash >= 0
        assert all(t['symbol'].startswith(('00', '60', '300', '301')) for t in result['execution']['trades'])
    assert len(sells) == 19
    assert not live.positions
    assert abs((live.cash / live.initial_cash - 1) * 100 - 83.05) < .5


def test_recorded_pool_and_trauma_block_buys_but_sell_old_position():
    from engine_core.strategy_engine.contracts import MarketSnapshot, Position
    from engine_core.strategy_engine.engine import StrategyEngine, spec_by_name
    from engine_core.strategy_engine.ledger import SingleAccountLedger
    from engine_core.strategy_engine.regime import evaluate_tld_trauma_state
    root = Path('/home/exedev/fw/evidence')
    with (root / 'C1859/pure_t1_pool_counts.csv').open(encoding='utf-8', newline='') as stream:
        overflow = next(int(r['pure_t1_pool_count']) for r in csv.DictReader(stream) if int(r['pure_t1_pool_count']) > 30)
    with (root / 'C1855/tld_longspan_candidates.csv').open(encoding='utf-8', newline='') as stream:
        loss = next(r for r in csv.DictReader(stream) if r['px_25'] and r['exit_45'] and r['exit_date'] and
                    100 * (float(r['exit_45']) / float(r['px_25']) * .998 / 1.002 - 1) <= -5)
    event = {'entry_date': loss['date'], 'exit_date': loss['exit_date'],
             'day_ret_pct': 100 * (float(loss['exit_45']) / float(loss['px_25']) * .998 / 1.002 - 1)}
    assert evaluate_tld_trauma_state([event], event['exit_date'])[0] == 'ON'
    assert evaluate_tld_trauma_state([event], event['exit_date'], include_trade_date=True)[0] == 'OFF'
    rows = _recorded_tld_rows()
    held = next(r for r in rows if r['close_t1'])
    for meta, reason in (({'pool_count': overflow, 'trauma_state': 'ON'}, 'POOL_OVERFLOW'),
                         ({'pool_count': 1, 'trauma_state': 'OFF'}, 'TRAUMA_SLEEP')):
        ledger = SingleAccountLedger(cost_bps=40)
        ledger.cash = 0
        ledger.positions = [Position(held['symbol'], 100, held['close_t1'], '2026-11-09', '1')]
        snapshot = MarketSnapshot('2026-11-10', '2026-11-09', '2026-11-10T09:45:00', {}, (), (), {},
                                  quotes_094500={held['symbol']: {'bp1': held['close_t1'], 'bv1': 1}},
                                  tld_auction_candidates=rows, tld_meta=meta)
        result = StrategyEngine(spec_by_name()['tld_auction_lift'], ledger).run_intraday(snapshot)
        assert result['regime']['label'] == 'TLD_OFF' and result['regime']['reasons'][0].startswith(reason)
        assert [t['side'] for t in result['execution']['trades']] == ['SELL']
        assert not ledger.positions and ledger.cash > 0


def test_eod_tld_watch_three_states():
    from engine_core.strategy_engine.mailer import build_eod_shadow_email
    root = Path('/home/exedev/fw/evidence')
    with (root / 'C1859/pure_t1_pool_counts.csv').open(encoding='utf-8', newline='') as stream:
        counts = [int(r['pure_t1_pool_count']) for r in csv.DictReader(stream)]
    for state, count, expected in (('OFF', min(counts), '明日屠龙刀休战'),
                                   ('ON', min(counts), '明日关注屠龙刀'),
                                   ('ON', max(counts), '明日屠龙刀待定/偏挤')):
        mark = {'nav': 1., 'max_drawdown': 0., 'cash': 100, 'equity': 100, 'positions': [],
                'eod_tld_watch': {'next_trauma_state': state, 'next_kline_pre_pool_count': count}}
        msg = build_eod_shadow_email('2026-11-10', {'tld_auction_lift': mark}, recipients=['412826313@qq.com'])
        for part in ('plain', 'html'):
            body = msg.get_body(preferencelist=(part,)).get_content()
            assert '明日屠龙刀预警' in body and expected in body and str(count) in body


def test_recorded_candidates_obey_water_rule_and_order():
    path = Path('/home/exedev/fw/evidence/C1839/auction_candidates_31d.csv')
    with path.open(encoding='utf-8', newline='') as stream:
        rows = list(csv.DictReader(stream))
    fields = ('sig24_buyable', 'px_24', 'close_t1', 'limit_pct', 'pct_chg_t2',
              'amt_t2_yi', 'pct_chg_t1', 'dde_ratio_t1', 'd_chg_20_24', 'chg_24')
    candidates = [{**r, **{k: float(r[k]) if r[k] else None for k in fields}}
                  for r in rows if r['trade_date'] == '2026-11-10']
    result = TldAuctionLiftSelector().select(SimpleNamespace(tld_auction_candidates=candidates))
    assert result.picks
    assert TldAuctionLiftSelector().max_picks == 1 and len(result.picks) <= 1
    assert list(result.picks) == sorted(result.picks, key=lambda p: (-p[3], p[0]))
    assert all(0 < row['chg_24'] <= 4 for row in result.evidence)


def test_default_disabled_and_recorded_replay():
    from collections import defaultdict
    from dataclasses import replace
    from engine_core.strategy_engine.contracts import MarketSnapshot
    from engine_core.strategy_engine.engine import StrategyEngine, spec_by_name
    from engine_core.strategy_engine.ledger import SingleAccountLedger
    from engine_core.strategy_engine.regime import AuctionAlwaysOnRegime

    spec = spec_by_name()['tld_auction_lift']
    assert not spec.enabled
    assert spec.data_needs == frozenset({'tld_auction', 't4500'})
    spec = replace(spec, selector=TldAuctionLiftSelector(max_picks=3), regime=AuctionAlwaysOnRegime(1.0, 1.0), conflict_switch_sell_quotes_attr='quotes_0925_tld', conflict_switch_buy_quotes_attr='quotes_093005_tld')
    root = Path('/home/exedev/fw/evidence')
    with (root / 'C1839/auction_candidates_31d.csv').open(encoding='utf-8', newline='') as stream:
        rows = list(csv.DictReader(stream))
    with (root / 'C1847/tld_switch_quotes_cache.csv').open(encoding='utf-8', newline='') as stream:
        cache = {(r['trade_date'], r['symbol'], r['exit1_date']): r for r in csv.DictReader(stream)}
    numeric = ('sig24_buyable', 'px_24', 'close_t1', 'limit_pct', 'pct_chg_t2', 'amt_t2_yi',
               'pct_chg_t1', 'dde_ratio_t1', 'd_chg_20_24', 'chg_24', 'px_25', 'buy25_fillable',
               'sell1_bp1_px', 'sell1_bv1')
    groups = defaultdict(list)
    for r in rows:
        groups[r['trade_date']].append({**r, **{k: float(r[k]) if r[k] else None for k in numeric}})
    days = sorted(groups)[:-1]
    by_symbol = {(r['trade_date'], r['symbol']): r for group in groups.values() for r in group}
    ledger = SingleAccountLedger(initial_cash=1, cost_bps=spec.cost_bps)
    engine = StrategyEngine(spec, ledger)
    switches, sells, trades = [], 0, []
    timeline = sorted(set(days) | {r['exit1_date'] for day in days for r in groups[day] if r['exit1_date']})
    for day in timeline:
        candidates = groups.get(day, []) if day in days else []
        q25, q30, q45 = {}, {}, {}
        selected = spec.selector.select(SimpleNamespace(tld_auction_candidates=candidates)).picks
        for symbol, _, _, _ in selected:
            r = by_symbol[(day, symbol)]
            q = cache.get((day, symbol, r['exit1_date']), {})
            valid25 = r['buy25_fillable'] == 1 and r['px_25'] and r['px_25'] <= min(r['close_t1'] * (1 + r['limit_pct']/100), r['px_24']*1.03)+1e-9
            if valid25:
                q25[symbol] = {'ap1': r['px_25'], 'av1': 1, 'px': r['px_25']}
            ap = float(q['open30_ap1']) if q.get('open30_ap1') else 0
            if valid25 and q.get('open30_buyable') == '1' and ap > 0 and ap <= min(r['close_t1']*(1+r['limit_pct']/100),r['px_25']*1.02)+1e-9:
                q30[symbol] = {'ap1': ap, 'av1': 1, 'px': ap}
        for pos in ledger.positions:
            r = by_symbol.get((pos.buy_date, pos.symbol))
            if not r or r['exit1_date'] != day:
                continue
            q = cache.get((pos.buy_date, pos.symbol, day), {})
            if q.get('exit1_0925_source') == 'auction_v2' and q.get('exit1_0925_locked') == '0' and q.get('exit1_0925_auction_px'):
                px = float(q['exit1_0925_auction_px'])
                q25.setdefault(pos.symbol, {}).update(bp1=px, bv1=1, px=px)
            if r['sell1_bp1_px'] and r['sell1_bv1']:
                q45[pos.symbol] = {'bp1': r['sell1_bp1_px'], 'bv1': r['sell1_bv1']}
        snap = MarketSnapshot(day, '1900-01-01', day+'T09:45:00', {}, (), (), {},
                              quotes_094500=q45, tld_auction_candidates=candidates,
                              quotes_0925_tld=q25, quotes_093005_tld=q30)
        result = engine.run_intraday(snap)
        if result['conflict_switch']:
            switches.append(day)
        trades.extend(result['execution']['trades'])
        sells += sum(t['side'] == 'SELL' for t in result['execution']['trades'])
        assert ledger.cash >= 0
    assert switches == ['2026-11-10', '2026-11-26', '2026-12-07']
    assert not any(str(t['symbol']).startswith('68') for t in trades)
    assert sells == 11
    assert abs((ledger.cash - 1)*100 - 59.37) < .05


def test_tld_email_conflict_action_and_title():
    from engine_core.strategy_engine.mailer import build_tld_0924_email
    with Path('/home/exedev/fw/evidence/C1839/auction_candidates_31d.csv').open(encoding='utf-8', newline='') as stream:
        rows = list(csv.DictReader(stream))
    chosen = next(r for r in rows if r['trade_date'] == '2026-11-10' and r['px_24'])
    held = next(r for r in rows if r['symbol'] == '301583' and r['close_t1'])
    payload = {'picks': [{'symbol': chosen['symbol'], 'name': chosen['name'], 'px_24': float(chosen['px_24']),
                          'limit_order_px': float(chosen['px_24']) * 1.03}],
               'conflict_switch': True, 'single_slot_weight_pct': 100.0,
               'held_positions': [{'symbol': held['symbol'], 'name': held['name'], 'cost_basis': float(held['close_t1'])}]}
    message = build_tld_0924_email('2026-12-09', payload, recipients=['412826313@qq.com'])
    assert '冲突切仓' not in message['Subject']
    body = message.get_body(preferencelist=('plain',)).get_content()
    assert '09:24:20~09:25:00' in body and '次日09:45卖出' in body and '09:30:05' not in body


def test_0925_sell_missing_null_and_locked_never_uses_open_tick(monkeypatch):
    from engine_core.strategy_engine import adapters
    monkeypatch.setattr(adapters, '_load_daily_dde', lambda *a: {})
    monkeypatch.setattr(adapters, '_tld_open_ticks', lambda reader, day, symbols: (_ for _ in ()).throw(AssertionError('held tick queried')) if symbols else {})
    with Path('/home/exedev/fw/evidence/C1839/auction_candidates_31d.csv').open(encoding='utf-8', newline='') as stream:
        observed = next(r for r in csv.DictReader(stream) if r['close_t1'] and r['px_25'])
    symbol = observed['symbol']
    close = float(observed['close_t1'])
    px = round(float(observed['px_25']) * 1000)
    bars = {observed['t2_date']: {}, observed['prev_date']: {symbol: {'close': close}}}
    # Fault injection changes only the observed snapshot's availability and lock state.
    for row in ({}, {'px_milli': None, 'limit_state': 0},
                {'px_milli': px, 'limit_state': -1}, {'px_milli': px, 'limit_state': None}):
        monkeypatch.setattr(adapters, '_load_auction_v2', lambda *a, row=row: {(symbol, '0925'): row})
        _, q25, _ = adapters._build_tld_auction_inputs(None, observed['trade_date'], bars, sorted(bars), {}, held_symbols=[symbol])
        assert q25[symbol]['bv1'] == 0.0


def test_normal_email_and_cli_silent_zero(monkeypatch):
    from engine_core.strategy_engine import cli, mailer
    import csv
    with Path('/home/exedev/fw/evidence/C1839/auction_candidates_31d.csv').open(encoding='utf-8', newline='') as stream:
        row = next(r for r in csv.DictReader(stream) if r['trade_date'] == '2026-11-10' and r['px_24'])
    pick = {'symbol': row['symbol'], 'name': row['name'], 'px_24': float(row['px_24']), 'limit_order_px': float(row['px_24']) * 1.03}
    payload = {'enabled': True, 'email_enabled': True, 'gate_open': True, 'picks': [pick], 'single_slot_weight_pct': 100.0}
    msg = mailer.build_tld_0924_email('2026-11-10', payload, recipients=['412826313@qq.com'])
    assert '屠龙刀竞价' in msg['Subject'] and '冲突切仓' not in msg['Subject']
    assert '09:45' in msg.get_body(preferencelist=('plain',)).get_content()
    args = SimpleNamespace(td_config=None, shadow_dir=None, stock_static=None, email_to='412826313@qq.com', subject_prefix=None, no_email=False)
    monkeypatch.setattr(cli, 'load_live_tld_0924_inputs', lambda *a: {**payload, 'picks': []})
    monkeypatch.setattr(cli, 'send_shadow_email', lambda *a: (_ for _ in ()).throw(AssertionError('empty email')))
    result = cli._tld_auction_0924(args, '2026-11-10')
    assert result['email_status'] == 'skipped' and result['detail'] == 'tld_auction_0924 skipped (0 picks)'


def test_intraday_email_renders_recorded_tld_selection():
    from engine_core.strategy_engine.contracts import MarketSnapshot
    from engine_core.strategy_engine.engine import StrategyEngine, spec_by_name
    from engine_core.strategy_engine.ledger import SingleAccountLedger
    from engine_core.strategy_engine.mailer import build_intraday_shadow_email
    fields = ('sig24_buyable', 'px_24', 'close_t1', 'limit_pct', 'pct_chg_t2', 'amt_t2_yi', 'pct_chg_t1', 'dde_ratio_t1', 'd_chg_20_24', 'chg_24')
    with Path('/home/exedev/fw/evidence/C1839/auction_candidates_31d.csv').open(encoding='utf-8', newline='') as stream:
        rows = [{**r, **{k: float(r[k]) if r[k] else None for k in fields}} for r in csv.DictReader(stream) if r['trade_date'] == '2026-11-10']
    snapshot = MarketSnapshot('2026-11-10', '2026-11-09', '2026-11-10T09:45:00', {}, (), (), {}, tld_auction_candidates=rows)
    result = StrategyEngine(spec_by_name()['tld_auction_lift'], SingleAccountLedger()).run_intraday(snapshot)
    assert result['selection']['picks']
    msg = build_intraday_shadow_email('2026-11-10', {'tld_auction_lift': result}, recipients=['412826313@qq.com'])
    assert '屠龙刀' in msg['Subject']


def test_tld_0924_html_divs_are_balanced():
    from engine_core.strategy_engine.mailer import build_tld_0924_email
    msg = build_tld_0924_email('2026-11-10', {'picks': []}, recipients=['412826313@qq.com'])
    html = msg.get_body(preferencelist=('html',)).get_content()
    assert html.count('<div') == html.count('</div>')


def _recorded_tld_rows():
    fields = ('sig24_buyable', 'px_24', 'close_t1', 'limit_pct', 'pct_chg_t2',
              'amt_t2_yi', 'pct_chg_t1', 'dde_ratio_t1', 'd_chg_20_24', 'chg_24')
    with Path('/home/exedev/fw/evidence/C1839/auction_candidates_31d.csv').open(encoding='utf-8', newline='') as stream:
        return [{**r, **{k: float(r[k]) if r[k] else None for k in fields}}
                for r in csv.DictReader(stream) if r['trade_date'] == '2026-11-10']


def _switch_case(*, locked=False, drain=False):
    from dataclasses import replace
    from engine_core.strategy_engine.contracts import MarketSnapshot, Position
    from engine_core.strategy_engine.engine import StrategyEngine, spec_by_name
    from engine_core.strategy_engine.ledger import SingleAccountLedger
    from engine_core.strategy_engine.regime import AuctionAlwaysOnRegime
    rows = _recorded_tld_rows()
    picks = TldAuctionLiftSelector().select(SimpleNamespace(tld_auction_candidates=rows)).picks
    held = next(r for r in rows if r['symbol'] not in {p[0] for p in picks} and r['close_t1'])
    price = held['close_t1']
    ledger = SingleAccountLedger(cost_bps=40)
    ledger.cash = 0
    ledger.positions = [Position(held['symbol'], 100, price, '2026-11-09', '1')]
    snapshot = MarketSnapshot('2026-11-10', '2026-11-09', '2026-11-10T09:45:00', {}, (), (), {},
        quotes_094500={held['symbol']: {'bp1': price, 'bv1': 1}}, tld_auction_candidates=rows,
        quotes_0925_tld={held['symbol']: {'bp1': price, 'bv1': 0 if locked else 1}},
        quotes_093005_tld={})
    spec = replace(spec_by_name()['tld_auction_lift'], regime=AuctionAlwaysOnRegime(1.0, 1.0), conflict_switch_sell_quotes_attr='quotes_0925_tld', conflict_switch_buy_quotes_attr='quotes_093005_tld')
    result = StrategyEngine(spec, ledger).run_intraday(snapshot, drain_only=drain)
    return ledger, result, held, price


def test_conflict_locked_sell_preserves_position_and_zero_cash():
    ledger, result, held, _ = _switch_case(locked=True)
    assert result['conflict_switch'] and result['execution']['sell_lockups'] == 1
    assert ledger.cash == 0 and [p.symbol for p in ledger.positions] == [held['symbol']]
    assert not result['execution']['trades']


def test_conflict_unbuyable_open_preserves_sale_proceeds():
    # The over-limit 09:30 quote is filtered out upstream, leaving no buyable quote.
    ledger, result, _, price = _switch_case()
    assert result['conflict_switch'] and not ledger.positions
    assert [t['side'] for t in result['execution']['trades']] == ['SELL']
    assert ledger.cash == price * 100 * (1 - 40 / 20000)


def test_drain_only_sells_at_0945_without_switch_or_buy():
    ledger, result, _, _ = _switch_case(drain=True)
    assert not result['conflict_switch'] and not ledger.positions
    assert [t['side'] for t in result['execution']['trades']] == ['SELL']
    assert ledger.cash > 0


def test_live_0924_disabled_empty_snapshot_and_conflict(monkeypatch, tmp_path):
    import pytest
    from engine_core.strategy_engine import adapters, engine
    from engine_core.sentiment_review.adapters import td_reader
    rows = _recorded_tld_rows()
    monkeypatch.setattr(engine, 'load_strategies_config', lambda *a: {})
    assert not adapters.load_live_tld_0924_inputs('2026-11-10', None, tmp_path)['enabled']
    monkeypatch.setattr(engine, 'is_strategy_enabled', lambda *a: True)
    monkeypatch.setattr(engine, 'is_strategy_email_enabled', lambda *a: True)
    monkeypatch.setattr(td_reader, 'TDReader', lambda **kw: None)
    monkeypatch.setattr(adapters, '_bars', lambda *a: {'2026-11-06': {}, '2026-11-09': {}})
    monkeypatch.setattr(adapters, '_live_names', lambda *a: ({}, {}))
    monkeypatch.setattr(adapters, '_load_daily_dde', lambda *a: {})
    monkeypatch.setattr(adapters, '_load_auction_v2', lambda *a: {})
    with pytest.raises(ValueError, match='0924 auction snapshot not ready'):
        adapters.load_live_tld_0924_inputs('2026-11-10', None, tmp_path)
    monkeypatch.setattr(adapters, '_build_tld_auction_inputs', lambda *a, **kw: (rows, {}, {}))
    held = next(r for r in rows if r['close_t1'])
    monkeypatch.setattr(engine, '_saved_state', lambda *a: {'ledger': {'cash': 0, 'positions': [
        {'symbol': held['symbol'], 'qty': 1, 'cost_basis': held['close_t1'], 'buy_date': '2026-11-09'}]}})
    result = adapters.load_live_tld_0924_inputs('2026-11-10', None, tmp_path)
    assert result['picks'] and result['gate_open'] == (result['pool_count'] <= 30)
    assert 'conflict_switch' not in result and 'held_positions' not in result
    monkeypatch.setattr(adapters, '_build_tld_auction_inputs', lambda *a, **kw: ([], {}, {}))
    result = adapters.load_live_tld_0924_inputs('2026-11-10', None, tmp_path)
    assert not result['picks'] and result['gate_open']


def test_cli_0924_signal_returns_send_receipt(monkeypatch):
    from engine_core.strategy_engine import cli
    from engine_core.report_mailer import SendReceipt
    row = _recorded_tld_rows()[0]
    payload = {'enabled': True, 'email_enabled': True, 'gate_open': True, 'picks': [row]}
    args = SimpleNamespace(td_config=None, shadow_dir=None, stock_static=None, email_to='412826313@qq.com', subject_prefix=None, no_email=False)
    monkeypatch.setattr(cli, 'load_live_tld_0924_inputs', lambda *a: payload)
    sent = []
    receipt = SendReceipt('sent', 1, 123, 0.1, 'recorded-test')
    monkeypatch.setattr(cli, 'send_shadow_email', lambda msg: sent.append(msg) or receipt)
    result = cli._tld_auction_0924(args, '2026-11-10')
    assert len(sent) == 1 and result['email_status'] == 'sent'
    assert result['email_receipt']['message_id'] == 'recorded-test'


def test_cli_0924_blocked_gates_do_not_send(monkeypatch):
    from engine_core.strategy_engine import cli
    row = _recorded_tld_rows()[0]
    args = SimpleNamespace(td_config=None, shadow_dir=None, stock_static=None, email_to='412826313@qq.com', subject_prefix=None, no_email=False)
    monkeypatch.setattr(cli, 'send_shadow_email', lambda *a: (_ for _ in ()).throw(AssertionError('blocked email')))
    with Path('/home/exedev/fw/evidence/C1859/pure_t1_pool_counts.csv').open(encoding='utf-8', newline='') as stream:
        count = next(int(r['pure_t1_pool_count']) for r in csv.DictReader(stream) if int(r['pure_t1_pool_count']) > 30)
    for reason in ('pool_overflow', 'trauma_sleep'):
        payload = {'enabled': True, 'email_enabled': True, 'gate_open': False, 'picks': [row],
                   'pool_count': count, 'pool_cap': 30, 'gate_block_reason': reason}
        monkeypatch.setattr(cli, 'load_live_tld_0924_inputs', lambda *a: payload)
        result = cli._tld_auction_0924(args, '2026-11-10')
        assert result['email_status'] == 'skipped' and reason in result['detail']


def test_tld_eod_email_renders_chinese_strategy_name():
    from engine_core.strategy_engine.mailer import build_eod_shadow_email
    marks = {'tld_auction_lift': {'nav': 1., 'max_drawdown': 0., 'cash': 100, 'equity': 100, 'positions': []}}
    msg = build_eod_shadow_email('2026-11-10', marks, recipients=['412826313@qq.com'])
    assert '屠龙刀' in msg.get_body(preferencelist=('html',)).get_content()


def test_recorded_selector_account_permissions_and_amount():
    rows = _recorded_tld_rows()
    for row in rows:
        if row.get('match_amt_24_yi'):
            row['match_amt_24_yuan'] = float(row['match_amt_24_yi']) * 1e8
    result = TldAuctionLiftSelector().select(SimpleNamespace(tld_auction_candidates=rows))
    assert result.picks
    assert all(str(p[0]).startswith(('00', '60', '300', '301')) for p in result.picks)
    for item in result.evidence:
        source = next(r for r in rows if r['symbol'] == item['symbol'])
        if source.get('match_amt_24_yuan') is not None:
            assert item['match_amt_24_wan'] == round(source['match_amt_24_yuan'] / 10000, 1)


def test_recorded_auction_amount_email():
    from engine_core.strategy_engine.mailer import build_tld_0924_email
    with Path('/home/exedev/fw/evidence/C1839/auction_candidates_31d.csv').open(encoding='utf-8', newline='') as stream:
        rows = list(csv.DictReader(stream))
    for thin in (True, False):
        row = next(r for r in rows if r['match_amt_24_yi'] and r['px_24']
                   and (float(r['match_amt_24_yi']) * 10000 < 100) == thin)
        amount = float(row['match_amt_24_yi']) * 10000
        pick = {'symbol': row['symbol'], 'name': row['name'], 'px_24': float(row['px_24']),
                'match_amt_24_wan': amount}
        msg = build_tld_0924_email(row['trade_date'], {'picks': [pick]}, recipients=['412826313@qq.com'])
        for part in ('plain', 'html'):
            body = msg.get_body(preferencelist=(part,)).get_content()
            assert f'09:24匹配额 {amount:.1f}万' in body
            assert ('竞价偏薄注意滑点' in body) == thin
