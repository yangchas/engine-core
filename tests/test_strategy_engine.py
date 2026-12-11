import json
from dataclasses import replace

import pytest

from engine_core.strategy_engine import (MarketSnapshot, StockCandidate, SelectionResult, RegimeDecision,
    Position, OrderIntent, WeatherSoloRegime, Pos20Regime, MainThemeNormalizedAccelSelector,
    SyncSwitchPortfolioPolicy, SingleAccountLedger, RegimeHistoryStore, StrategyEngine, default_strategy_specs)


def snapshot(**kwargs):
    values = dict(trade_date='2026-01-12', prior_trade_date='2026-01-09', asof_ts='2026-01-12T09:45:30',
                  regime_raw={'gap': 1, 'top100_avg_pct': 2, 'pos20_med': 35, 'up_ratio': 1, 'net_lu': 1,
                              'yest_2p_avg_pct': 1, 'high_minus_low_pp': 1, 'yw_pp': 1},
                  themes=[{'theme': 'A', 'p45': 3}], candidates=[], quotes_0945={})
    values.update(kwargs)
    return MarketSnapshot(**values)


def candidate(symbol, **kwargs):
    values = dict(symbol=symbol, name='公司', theme='A', ret_25=0, ret_45=6, intraday_pos_45=.8,
                  amt_45_yuan=4e7, ask1=10, av1=100, prev_streak=0, prev_broken=0)
    values.update(kwargs)
    return StockCandidate(**values)


def test_snapshot_guards():
    with pytest.raises(ValueError): snapshot(prior_trade_date='2026-01-12')
    with pytest.raises(ValueError): snapshot(asof_ts='2026-01-11T09:45:30')


def test_regime_swaps_and_warmup():
    snap = snapshot()
    assert WeatherSoloRegime().detect(snap).label == 'RED'
    history = [{**snap.regime_raw, 'trade_date': f'2025-12-{i:02}', 'time': '09:45'} for i in range(1, 11)]
    assert WeatherSoloRegime().detect(snap, history).label == 'WARM_SOLO'
    assert Pos20Regime().detect(snap).label == 'WARM'
    assert Pos20Regime(40).detect(snap).label == 'COLD'
    assert WeatherSoloRegime().detect(replace(snap, regime_raw={**snap.regime_raw, 'gap': .1}), history).label == 'CROWDED'
    assert WeatherSoloRegime(temp_threshold=101).detect(snap, history).label == 'COLD_SOLO'


def test_c1638_prev_regime_ignores_today():
    from engine_core.strategy_engine.regime import PrevWeatherSoloRegime
    snap = snapshot(regime_raw={'gap': -100})
    raw = snapshot().regime_raw
    history = [{**raw, 'trade_date': f'2025-12-{i:02}', 'time': '09:45'} for i in range(1, 11)]
    history.append({**raw, 'trade_date': snap.prior_trade_date, 'time': '09:45'})
    assert PrevWeatherSoloRegime().detect(snap, history).label == 'WARM_SOLO'
    history[-1]['gap'] = .1
    assert PrevWeatherSoloRegime().detect(snap, history).label == 'CROWDED'
    assert PrevWeatherSoloRegime().detect(snap, history[:-1]).label == 'RED'


def test_c1638_selection_and_in_memory_themes():
    from engine_core.strategy_engine.adapters import _solo_candidates
    from engine_core.strategy_engine.selector import SoloVol3xLift35Selector
    members = {'主题': {'600001', '600002', '600003', '600004'}, '宽基': {'600005'}}
    names = {s: '公司' for group in members.values() for s in group}
    today = {s: {'px_milli': 10100, 'pc_milli': 10000, 'amt_yuan': 400} for s in names}
    past = [{s: {**row, 'amt_yuan': 100} for s, row in today.items()} for _ in range(5)]
    opening = {s: {'px_milli': 10200 + i * 100, 'pc_milli': 10000, 'ap1_milli': 10000, 'av1': 1} for i, s in enumerate(sorted(names))}
    opening['600004']['av1'] = 0
    registry = {'rows': [{'name': '主题', 'class': 'THEME'}, {'name': '宽基', 'class': 'BROAD'}]}
    rows = _solo_candidates(registry, members, names, today, past, opening, {'active_monitoring_symbols': ['600002']})
    snap = snapshot(quotes_093505=opening, solo_vol3x_candidates=rows)
    result = SoloVol3xLift35Selector().select(snap)
    assert [p[0] for p in result.picks] == ['600003', '600001']
    assert '主题' in result.evidence[0]['reason'] and '4.00' in result.evidence[0]['reason']
    snap = replace(snap, regime_raw={'preopen_market_history': {'high_board_crowd_alert': True}})
    assert len(SoloVol3xLift35Selector().select(snap).picks) == 1
    assert _solo_candidates(registry, members, names, today, past[:-1], opening, {}) == []


def test_c1641_reference_preserves_real_multiple_memberships(monkeypatch):
    import gzip
    from pathlib import Path
    from engine_core.data_pipeline.reference_snapshot_td import ReferenceSnapshotStore
    from engine_core.strategy_engine.adapters import _solo_reference
    root = Path('tests/fixtures/real/core_artifacts/c594')
    def rows(dataset, day):
        with gzip.open(root / dataset / day / 'current/rows.jsonl.gz', 'rt') as f:
            return [json.loads(line) for line in f]
    registry, members = rows('plate_registry', '2026-10-13'), rows('plate_members', '2026-10-28')
    names = {r.get('code') or r.get('plate_code'): r['name'] for r in registry}
    groups = {}
    for row in members:
        if row['plate_code'] in names:
            groups.setdefault(row['symbol'], set()).add(names[row['plate_code']])
    symbol, expected = next((s, v) for s, v in groups.items() if len(v) > 1)
    def read(self, dataset, cutoff):
        return {'rows': registry if dataset == 'plate_registry' else members}
    monkeypatch.setattr(ReferenceSnapshotStore, 'read_as_of', read)
    class Reader:
        connect_options = {}
        def read_members(self, *args):
            return {'rows': []}
    _, actual, _ = _solo_reference(Reader(), '2026-12-03T09:25:00+08:00')
    assert all(symbol in actual[name] for name in expected)


def test_c1641_selector_rejects_nonpositive_real_price_changes():
    from engine_core.strategy_engine.selector import SoloVol3xLift35Selector
    with open('tests/fixtures/real/td_stock_tick_2026-11-16_002129_092457_092503_1352.json') as f:
        data = json.load(f)
    first, last = (dict(zip(data['columns'], r)) for r in data['rows'])
    for change in (0, 100 * (last['px_milli'] - first['px_milli']) / first['pc_milli']):
        row = dict(symbol=last['symbol'], name='公司', theme='主题', crowding_multiple=4.,
                   lift_35=change, ask1_35=last['ap1_milli'] / 1000, av1_35=last['av1'])
        assert not SoloVol3xLift35Selector().select(snapshot(solo_vol3x_candidates=[row])).picks


def test_c1639_solo_allows_one_missing_auction_member():
    from engine_core.strategy_engine.adapters import _solo_candidates
    symbols = {'600001', '600002', '600003', '600004'}
    registry = {'rows': [{'name': '主题', 'class': 'THEME'}]}
    today = {s: {'px_milli': 10100, 'pc_milli': 10000, 'amt_yuan': 400} for s in symbols if s != '600004'}
    past = [{s: {**row, 'amt_yuan': 100} for s, row in today.items()} for _ in range(5)]
    rows = _solo_candidates(registry, {'主题': symbols}, {}, today, past, {}, {})
    assert {r['symbol'] for r in rows} == symbols
    assert all(r['crowding_multiple'] == 4 for r in rows)
    del past[2]['600003']
    assert _solo_candidates(registry, {'主题': symbols}, {}, today, past, {}, {}) == []


@pytest.mark.live
def test_c1642_real_snapshot_excludes_cross_theme_spd(monkeypatch):
    from engine_core.strategy_engine import adapters, engine
    from engine_core.strategy_engine.selector import SoloVol3xLift35Selector
    monkeypatch.setattr(engine, 'resolve_strategy_specs',
                        lambda _: [s for s in engine.all_strategy_specs() if s.name == 'solo_vol3x_lift35'])
    snap = adapters.load_live_shadow_snapshot('2026-12-03', '/home/exedev/validation/operator-runs/taos-cfg')
    assert all(c['theme'] != 'SPD' for c in snap.solo_vol3x_candidates)
    assert all(p[0] != '300253' for p in SoloVol3xLift35Selector().select(snap).picks)


@pytest.mark.live
def test_c1640_solo_static_names_fill_missing_reference_names(monkeypatch):
    from engine_core.strategy_engine import adapters, engine
    from engine_core.strategy_engine.selector import SoloVol3xLift35Selector

    reference = adapters._solo_reference
    def without_reference_names(reader, cutoff):
        registry, members, _ = reference(reader, cutoff)
        return registry, members, {}
    monkeypatch.setattr(adapters, '_solo_reference', without_reference_names)
    monkeypatch.setattr(engine, 'resolve_strategy_specs',
                        lambda _: [s for s in engine.all_strategy_specs() if s.name == 'solo_vol3x_lift35'])
    snap = adapters.load_live_shadow_snapshot('2026-12-03', '/home/exedev/validation/operator-runs/taos-cfg')
    picks = SoloVol3xLift35Selector().select(snap).picks
    assert picks
    names = {c['symbol']: c['name'] for c in snap.solo_vol3x_candidates}
    assert all(names[symbol] for symbol, *_ in picks)


@pytest.mark.parametrize('new_signal', [True, False])
def test_c1643_sell_timing_with_real_tick_quotes(monkeypatch, new_signal):
    from engine_core.strategy_engine.engine import all_strategy_specs
    from engine_core.strategy_engine.regime import PrevWeatherSoloRegime
    from engine_core.strategy_engine.selector import SoloVol3xLift35Selector

    def real_quote(symbol):
        from pathlib import Path
        path = next(Path('tests/fixtures/real').glob(f'td_stock_tick_2026-11-16_{symbol}_092430_092600_*.json'))
        data = json.loads(path.read_text())
        rows = (dict(zip(data['columns'], row)) for row in data['rows'])
        return next(row for row in rows if all(row.get(k, 0) > 0 for k in ('ap1_milli', 'bp1_milli', 'av1', 'bv1')))

    old, new = real_quote('002242'), real_quote('300779')
    from pathlib import Path
    path = next(Path('tests/fixtures/real').glob('td_stock_tick_2026-11-16_002242_092430_092600_*.json'))
    data = json.loads(path.read_text())
    later = next(dict(zip(data['columns'], row)) for row in reversed(data['rows'])
                 if dict(zip(data['columns'], row)).get('bp1_milli', 0) > 0 and dict(zip(data['columns'], row)).get('bv1', 0) > 0)
    monkeypatch.setattr(PrevWeatherSoloRegime, 'detect', lambda self, snap, history: RegimeDecision('WARM_SOLO', 1, 1, {}, ()))
    def select(self, snap):
        symbols = tuple(snap.quotes_093505)[-1:] if snap.solo_vol3x_candidates else ()
        return SelectionResult((), tuple((s, 1, snap.quotes_093505[s]['ap1_milli'] / 1000, '') for s in symbols), {})
    monkeypatch.setattr(SoloVol3xLift35Selector, 'select', select)
    spec = next(s for s in all_strategy_specs() if s.name == 'solo_vol3x_lift35')
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    engine = StrategyEngine(spec, ledger)
    day1 = snapshot(quotes_093505={old['symbol']: old}, solo_vol3x_candidates=[old])
    engine.run_intraday(day1)
    assert ledger.cash == pytest.approx(0)
    day2 = replace(day1, trade_date='2026-01-13', prior_trade_date='2026-01-12', asof_ts='2026-01-13T09:45:30',
                   quotes_093505={old['symbol']: old, new['symbol']: new}, quotes_094500={old['symbol']: later},
                   solo_vol3x_candidates=[new] if new_signal else [])
    trades = engine.run_intraday(day2)['execution']['trades']
    assert [t['side'] for t in trades] == (['SELL', 'BUY'] if new_signal else ['SELL'])
    assert trades[0]['price'] == (old if new_signal else later)['bp1_milli'] / 1000
    if new_signal:
        assert trades[1]['symbol'] == new['symbol']
        assert ledger.cash == pytest.approx(0)


def test_c1638_execution_and_mail():
    from engine_core.strategy_engine.engine import all_strategy_specs
    from engine_core.strategy_engine.mailer import build_intraday_shadow_email, RECIPIENT
    spec = next(s for s in all_strategy_specs() if s.name == 'solo_vol3x_lift35')
    assert not spec.enabled and spec.buy_quotes_attr == 'quotes_093505' and spec.sell_quotes_attr == 'quotes_094500'
    rows = [dict(symbol='600001', name='公司', theme='主题', crowding_multiple=4., lift_35=2., ask1_35=10., av1_35=1)]
    qbuy = {'600001': {'ap1_milli': 10000, 'av1': 1}, '600002': {'bp1_milli': 11000, 'bv1': 1}}
    snap = snapshot(quotes_093505=qbuy, quotes_094500={}, solo_vol3x_candidates=rows)
    raw = snapshot().regime_raw
    history = [{**raw, 'trade_date': f'2025-12-{i:02}'} for i in range(1, 11)] + [{**raw, 'trade_date': snap.prior_trade_date}]
    class Store:
        def before(self, day): return history
        def append(self, *args, **kwargs): pass
    ledger = SingleAccountLedger(cost_bps=0)
    ledger.positions = [Position('600002', 10, 8, '2026-01-09', 'old')]
    snap = replace(snap, quotes_094500={'600002': {'bp1_milli': 12000, 'bv1': 1}}, quotes_0945={'600002': {'bp1_milli': 20000, 'bv1': 1}})
    result = StrategyEngine(spec, ledger, Store()).run_intraday(snap)
    assert result['execution']['trades'][0]['price'] == 11
    assert result['execution']['trades'][1]['price'] == 10
    missing = replace(snap, quotes_093505={}, quotes_0945={'600001': {'ap1_milli': 20000, 'av1': 1}})
    no_buy = StrategyEngine(spec, SingleAccountLedger(cost_bps=0), Store()).run_intraday(missing)
    assert no_buy['execution']['trades'] == []
    msg = build_intraday_shadow_email(snap.trade_date, {spec.name: result}, recipients=[RECIPIENT])
    assert '新独秀' in msg.get_body(preferencelist=('html',)).get_content()


def test_selection_funnel_and_gem_cap():
    cs = [candidate('300001', ret_45=12), candidate('301002', ret_45=11), candidate('300003', ret_45=10),
          candidate('600001', ret_45=5), candidate('000001', prev_streak=2), candidate('000002', prev_broken=1),
          candidate('000003', intraday_pos_45=.69), candidate('000004', amt_45_yuan=1),
          candidate('000005', ret_45=8.01), candidate('000006', ask1=0), candidate('688001'),
          candidate('600002', name='ST stock')]
    result = MainThemeNormalizedAccelSelector().select(snapshot(candidates=cs))
    assert result.funnel_counts == {'theme_pool': 12, 'after_universe': 10, 'after_landmine': 8, 'after_buyable': 7, 'after_guardrails': 4, 'selected': 3, 'gem_count': 2}
    assert [p[0] for p in result.picks] == ['300001', '301002', '600001']
    assert result.theme_details == ({'theme': 'A', 'p45': 3},)
    assert result.evidence[0] == {'rank': 1, 'symbol': '300001', 'name': '公司', 'board': '创业板', 'limit_pct': 20.0, 'theme': 'A', 'ret_25': 0, 'ret_45': 12, 'path_25_45': 12, 'norm_accel': .6, 'intraday_pos_45': .8, 'amt_45_yi': .4, 'ask1': 10, 'av1': 100, 'prev_streak': 0, 'prev_broken': 0}


@pytest.mark.parametrize('label,exposure,cap,expected', [('WARM_SOLO', 1, .2, .4), ('COLD_SOLO', .5, .1, .2)])
def test_weight_cap_and_cash(label, exposure, cap, expected):
    picks = SelectionResult(('A',), (('600001', 1, 10, 'A'), ('600002', 1, 10, 'A')), {})
    regime = RegimeDecision(label, exposure, cap, {}, ())
    quotes = {s: {'ap1_milli': 10000, 'av1': 100} for s, *_ in picks.picks}
    intents = SyncSwitchPortfolioPolicy().plan(snapshot(quotes_0945=quotes), regime, picks, [])
    ledger = SingleAccountLedger(cost_bps=0)
    ledger.execute_intraday('2026-01-12', intents, quotes)
    assert ledger.cash == pytest.approx(1e6 * (1 - expected))


def test_hold_policy_and_execution():
    pos = Position('600001', 100, 10, '2026-01-09', '1')
    quotes = {'600001': {'ap1_milli': 0, 'av1': 0, 'bp1_milli': 11000, 'bv1': 100}}
    snap = snapshot(quotes_0945=quotes)
    regime = RegimeDecision('COLD', 0, 0, {}, ())
    selection = SelectionResult((), (), {})
    assert len(SyncSwitchPortfolioPolicy().plan(snap, regime, selection, [pos])) == 1
    assert not SyncSwitchPortfolioPolicy(True).plan(snap, regime, selection, [pos])
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=20)
    ledger.positions = [pos, Position('600002', 10, 10, '2026-01-12', '2')]
    result = ledger.execute_intraday('2026-01-12', [OrderIntent('SELL', '600001'), OrderIntent('SELL', '600002')], {'600001': {'bp1_milli': 0, 'bv1': 0}})
    assert result['sell_lockups'] == 1 and result['rejected'] == 1 and len(ledger.positions) == 2
    result = ledger.execute_intraday('2026-01-13', [OrderIntent('SELL', '600001'), OrderIntent('BUY', '600003', 2)], {'600001': {'bp1_milli': 11000, 'bv1': 1}, '600003': {'ap1_milli': 10000, 'av1': 1}})
    assert result['trades'][0]['fee'] == pytest.approx(1.1)
    assert result['trades'][1]['fee'] > 0 and ledger.cash >= 0
    ledger.mark_eod('2026-01-13', {'600002': 9, '600003': 10})
    assert SingleAccountLedger.from_dict(json.loads(json.dumps(ledger.to_dict()))).to_dict() == ledger.to_dict()


def test_c1935_kpl_missing_orderbook_fallback():
    from engine_core.strategy_engine.adapters import _fill_missing_orderbook
    base = {'px_milli': 10000, 'pc_milli': 10000, 'amt_yuan': 10000, 'vol_units': 100,
            'ap1_milli': 0, 'bp1_milli': 0, 'av1': 0, 'bv1': 0}
    rows = {'600001': dict(base), '600002': dict(base),
            '600003': dict(base, bp1_milli=11000, bv1=10),
            '600004': dict(base, ap1_milli=9000, av1=10),
            '600005': dict(base, amt_yuan=0),
            '600006': dict(base, px_milli=11000),
            '600007': dict(base, px_milli=9000),
            '300001': dict(base, px_milli=12000),
            '600008': dict(base, pc_milli=None)}
    preserved = {s: dict(rows[s]) for s in ('600003', '600004', '600005', '600008')}
    result = _fill_missing_orderbook(rows)
    for s, row in preserved.items():
        assert result[s] == row
    assert result['600006']['ap1_milli'] == result['600006']['av1'] == 0
    assert result['600007']['bp1_milli'] == result['600007']['bv1'] == 0
    assert result['300001']['ap1_milli'] == result['300001']['av1'] == 0
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    ledger.positions = [Position('600001', 10, 10, '2026-12-10', '1')]
    execution = ledger.execute_intraday('2026-12-11', [OrderIntent('SELL', '600001'), OrderIntent('BUY', '600002', 0.5)], result)
    assert [t['side'] for t in execution['trades']] == ['SELL', 'BUY']
    assert execution['sell_lockups'] == execution['rejected'] == 0


def test_history_and_engine(tmp_path):
    store = RegimeHistoryStore(tmp_path / 'history.jsonl')
    for day in ('2026-01-11', '2026-01-09', '2026-01-10'):
        store.append({'trade_date': day, 'time': '09:45'})
    store.append({'trade_date': '2026-01-10', 'time': '09:45'})
    assert [r['trade_date'] for r in store.before('2026-01-11')] == ['2026-01-09', '2026-01-10']
    with pytest.raises(ValueError): store.append({'trade_date': '2026-01-10', 'time': '15:00'})
    from engine_core.strategy_engine.engine import all_strategy_specs
    engine = StrategyEngine(next(s for s in all_strategy_specs() if s.name == 'baseline_low_pos20'), SingleAccountLedger(), store)
    assert engine.run_intraday(snapshot())['regime']['label'] == 'BASELINE_ON'
    assert engine.run_eod('2026-01-12', {})['nav'] == 1


def test_extract_regime_history_and_seed(tmp_path, monkeypatch, capsys):
    from engine_core.strategy_engine import cli
    from engine_core.strategy_engine.adapters import extract_regime_history
    factors = {'market_global': {'up_ratio': 0, 'yw_pp': 2, 'pos20_med': 3},
               'extremes': {'sealed_up': 2, 'sealed_down': 3},
               'ladder_relay': {'2p': {'avg_pct': None}, '1b': {'avg_pct': 0}},
               'top_amount_core': {'avg_pct': 4}, 'leader_divergence': {'high_minus_low_pp': 5},
               'theme_competition': {'top1_vs_top2_gap_pp': 6}}
    def day(d):
        return {'trade_date': d, 'timepoints': [{'trade_date': d, 'time': '09:45', 'factors': factors}]}
    data = {'intraday': [day('2026-01-02'), day('2026-01-01')]}
    records = extract_regime_history(data)
    assert [r['trade_date'] for r in records] == ['2026-01-01', '2026-01-02']
    assert records[0]['net_lu'] == -1 and records[0]['yest_2p_avg_pct'] == 0
    monkeypatch.setattr(cli, 'load_dataset', lambda _: data)
    out = tmp_path/'regime_history.jsonl'
    cli.main(['seed-history', '--dataset', 'unused', '--out', str(out)])
    first = out.read_text()
    cli.main(['seed-history', '--dataset', 'unused', '--out', str(out)])
    assert out.read_text() == first
    assert [json.loads(line) for line in first.splitlines()] == records


def test_shadow_run_persists_and_is_idempotent(tmp_path, monkeypatch):
    from engine_core.strategy_engine import cli
    snap = snapshot(candidates=[candidate('600001')], quotes_0945={'600001': {'ap1_milli': 10000, 'av1': 100, 'px_milli': 10000}})
    monkeypatch.setattr(cli, 'load_live_shadow_snapshot', lambda *args, **kwargs: snap)
    args = ['shadow-run', '--trade-date', snap.trade_date, '--td-config', 'unused', '--shadow-dir', str(tmp_path)]
    cli.main(args)
    cli.main(args)
    for spec in default_strategy_specs():
        log = [json.loads(line) for line in (tmp_path/(spec.name+'.jsonl')).read_text().splitlines()]
        assert len(log) == 1
        assert log[0]['selection']['funnel_counts']['selected'] == 0
        assert log[0]['stock_names']['600001'] == '公司'
        state = json.loads((tmp_path/(spec.name+'.json')).read_text())
        assert state['last_trade_date'] == snap.trade_date
    assert len((tmp_path/'regime_history.jsonl').read_text().splitlines()) == 1


def test_shadow_run_resilient_to_duplicate_and_interrupted_retries(tmp_path, monkeypatch):
    from engine_core.strategy_engine import cli
    snap = snapshot(candidates=[candidate('600001')], quotes_0945={'600001': {'ap1_milli': 10000, 'av1': 100, 'px_milli': 10000}})
    monkeypatch.setattr(cli, 'load_live_shadow_snapshot', lambda *args, **kwargs: snap)
    args = ['shadow-run', '--trade-date', snap.trade_date, '--td-config', 'unused', '--shadow-dir', str(tmp_path)]
    cli.main(args)
    # Simulate an interrupted crash and re-run appending duplicate lines
    spec_name = default_strategy_specs()[0].name
    log_file = tmp_path / f'{spec_name}.jsonl'
    duplicate_line = log_file.read_text().strip() + '\n'
    log_file.write_text(duplicate_line + duplicate_line)
    assert len(log_file.read_text().splitlines()) == 2
    # Verify _read_day_records tolerates duplicates without crashing
    records = cli._read_day_records(tmp_path, snap.trade_date, '.jsonl')
    assert spec_name in records
    # Verify re-running shadow-run cleanly deduplicates the log in-place
    (tmp_path / f'{spec_name}.json').unlink()
    cli.main(args)
    assert len(log_file.read_text().splitlines()) == 1


def test_shadow_adapter_uses_prior_bars_and_membership_fallback(monkeypatch):
    from engine_core.strategy_engine import adapters
    from engine_core.sentiment_review.adapters import td_reader
    calls = []
    class Reader:
        def __init__(self, **kwargs):
            assert kwargs == {'config': 'cfg'}
        def read(self, table, start, end):
            calls.append((table, start, end))
            return [{'ts': '2026-01-09', 'symbol': '600001', 'close': 10, 'high': 11, 'low': 9,
                     'amount_yuan': 1000, 'turnover_pct': 1}]
        def read_members(self, asof, retrospective):
            calls.append(('members', asof, retrospective))
            return {'rows': [{'symbol': '600001', 'plate_name': 'A', 'stock_name': '公司'}]} if retrospective else None
        def read_ticks(self, day, cutoff):
            calls.append(('ticks', day, cutoff))
            return [{'symbol': '600001', 'ts': day+' '+cutoff, 'px_milli': 10000, 'pc_milli': 10000,
                     'h_milli': 11000, 'l_milli': 9000, 'ap1_milli': 10000, 'av1': 1}]
    monkeypatch.setattr(td_reader, 'TDReader', Reader)
    monkeypatch.setattr(adapters, '_read_names', lambda path: {})
    snap = adapters.load_live_shadow_snapshot('2026-01-12', 'cfg')
    assert ('members', '2026-01-12T09:45:30+08:00', False) in calls
    assert ('members', None, True) in calls
    assert ('daily_kline', '2025-10-14', '2026-01-11') in calls
    assert snap.source_metadata['membership'] == 'latest_fallback'
    assert snap.source_metadata['kaipan'] == 'daily_kline_v1_fallback'
    assert snap.source_metadata['resonance_source'] == 'disabled'
    assert snap.candidates[0]['pos20_prev'] is None
    assert snap.regime_raw['yest_2p_avg_pct'] is None


def test_kline_fallback_streak_and_broken():
    from engine_core.strategy_engine.adapters import _kline_cohorts, _candidates
    dates = ['2026-01-07', '2026-01-08', '2026-01-09']
    bars = {
        dates[0]: {'300001': {'pre_close': 10, 'close': 10, 'high': 10}},
        dates[1]: {'300001': {'pre_close': 10, 'close': 12, 'high': 12}},
        dates[2]: {
            '300001': {'pre_close': 10, 'close': 12, 'high': 12},
            '600001': {'pre_close': 10, 'close': 10.9, 'high': 11},
            '000001': {'pre_close': 10.05, 'close': 11.06, 'high': 11.06},
            '600002': {'pre_close': 10, 'close': 10, 'high': 10},
            '600003': {'close': 10, 'high': 11},
        },
    }
    cohorts = _kline_cohorts(bars, dates)
    assert cohorts['official_streaks']['300001'] == 2
    assert cohorts['official_streaks']['600001'] == 0
    assert cohorts['official_streaks']['600002'] == 0
    assert cohorts['official_broken_symbols'] == {'600001'}
    # Half-up rounding makes 10.05 * 1.10 = 11.06; earlier missing bars
    # leave the length of this streak unknown.
    rows = _candidates({'A': set(bars[dates[-1]])}, {}, {}, {}, cohorts, [{'theme': 'A', 'p45': 1}])
    by_symbol = {row['symbol']: row for row in rows}
    assert by_symbol['000001']['prev_streak'] is None
    assert by_symbol['000001']['prev_broken'] == 0
    assert by_symbol['600003']['prev_streak'] is None
    assert by_symbol['600003']['prev_broken'] is None


def test_candidate_missing_quote_and_unavailable_cohort_are_not_zero():
    from engine_core.strategy_engine.adapters import _candidates
    ticks25 = {'600001': {'px_milli': 0, 'pc_milli': 10000}}
    ticks45 = {'600001': {'px_milli': 10500, 'pc_milli': 10000, 'h_milli': 11000,
                          'l_milli': 10000, 'ap1_milli': 10500, 'av1': 10}}
    rows = _candidates({'A': {'600001'}}, {'600001': '公司'}, ticks25, ticks45, {},
                       [{'theme': 'A', 'p45': 2}])
    assert rows[0]['ret_25'] is None
    assert rows[0]['prev_streak'] is None and rows[0]['prev_broken'] is None


def test_shadow_eod_marks_once_and_requires_held_closes(tmp_path, monkeypatch):
    from engine_core.strategy_engine import cli
    from engine_core.sentiment_review.adapters import td_reader
    calls = []
    class Reader:
        def __init__(self, config):
            assert config == 'cfg'
        def read(self, table, start, end):
            calls.append((table, start, end))
            return [{'symbol': '600001', 'close': 12}]
    monkeypatch.setattr(td_reader, 'TDReader', Reader)
    monkeypatch.setattr(cli, 'update_macro_regime_history', lambda *args, **kwargs: [])
    spec = default_strategy_specs()[0]
    ledger = SingleAccountLedger()
    ledger.positions = [Position('600001', 10, 10, '2026-01-09', '1')]
    state = tmp_path / (spec.name + '.json')
    state.write_text(json.dumps({'last_trade_date': '2026-01-12', 'ledger': ledger.to_dict()}))
    args = ['shadow-eod', '--trade-date', '2026-01-12', '--td-config', 'cfg', '--shadow-dir', str(tmp_path)]
    cli.main(args)
    cli.main(args)
    saved = json.loads(state.read_text())
    assert saved['last_eod_date'] == '2026-01-12'
    assert len(saved['ledger']['nav']) == 1
    assert json.loads((tmp_path / (spec.name + '.eod.jsonl')).read_text())['equity'] == 1000120
    assert calls == [('daily_kline', '2026-01-12', '2026-01-12')] * 2
    monkeypatch.setattr(Reader, 'read', lambda *args: [])
    with pytest.raises(ValueError, match='missing EOD close'):
        cli.main(['shadow-eod', '--trade-date', '2026-01-13', '--td-config', 'cfg', '--shadow-dir', str(tmp_path)])
    assert json.loads(state.read_text()) == saved


@pytest.mark.parametrize('mode', ['intraday', 'eod'])
def test_guardian_contract(tmp_path, monkeypatch, capsys, mode):
    import io
    import sys
    from engine_core.strategy_engine import cli
    from engine_core.sentiment_review.adapters import td_reader
    class Reader:
        def __init__(self, config): pass
        def read(self, *args): return []
    monkeypatch.setattr(td_reader, 'TDReader', Reader)
    monkeypatch.setattr(cli, 'update_macro_regime_history', lambda *args, **kwargs: [])
    monkeypatch.setattr(cli, 'load_live_shadow_snapshot', lambda *args, **kwargs: snapshot())
    args = ['guardian-run', '--mode', mode, '--td-config', 'cfg', '--shadow-dir', str(tmp_path)]
    monkeypatch.setattr(sys, 'stdin', io.StringIO('{"date":"2026-01-12"}'))
    assert cli.main(args) == 0
    result = capsys.readouterr()
    assert len(result.out.splitlines()) == 1
    response = json.loads(result.out)
    assert response['contract'] == 1 and response['status'] == 'ok'
    monkeypatch.setattr(sys, 'stdin', io.StringIO('invalid'))
    assert cli.main(args) == 1
    result = capsys.readouterr()
    assert len(result.out.splitlines()) == 1
    response = json.loads(result.out)
    assert response['status'] == 'failed' and response['error_code'] == 'SHADOW_ERROR'
    assert response['retryable'] is True and response['artifacts'] == []


def test_shadow_email_rendering():
    from engine_core.strategy_engine.mailer import build_intraday_shadow_email, build_eod_shadow_email
    names = [s.name for s in default_strategy_specs()]
    decision = {'regime': {'label': 'WARM_SOLO', 'target_exposure': 1, 'metrics': {'temperature': 53, 'gap': 2, 'top100_avg_pct': 3}},
                'regime_raw': {'pos20_med': 40}, 'selection': {'themes': ['芯片'], 'funnel_counts': {'theme_pool': 10, 'after_universe': 9, 'after_landmine': 8, 'after_buyable': 7, 'after_guardrails': 6, 'selected': 1, 'gem_count': 0}},
                'execution': {'cash': 900, 'trades': [{'side': 'BUY', 'symbol': '600001', 'qty': 10, 'price': 10, 'fee': 1}]},
                'positions': [{'symbol': '600001', 'qty': 10, 'cost_basis': 10}], 'source_metadata': {'membership': 'as_of', 'kaipan': 'fallback', 'stock_names': 'static'}}
    msg = build_intraday_shadow_email('2026-01-12', {n: decision for n in names}, recipients=['412826313@qq.com'])
    assert str(msg['Subject']).startswith('【09:45 早盘策略】早盘信号触发 · 买点1只(600001)')
    body = msg.get_body(preferencelist=('plain',)).get_content()
    assert all(x in body for x in ('temp45=53', 'pos20=40', '芯片', 'after_guardrails=6', '600001', '手续费=1.00', 'membership=as_of', *names))
    assert msg.get_body(preferencelist=('html',)) is not None
    selection = MainThemeNormalizedAccelSelector().select(snapshot(candidates=[candidate('600001', name='测试公司')], themes=[{'theme': 'A', 'p45': 3.5}]))
    from dataclasses import asdict
    decision['selection'] = asdict(selection)
    decision['stock_names'] = {'600001': '测试公司'}
    decision['regime'].update(label='CROWDED', target_exposure=0, max_single_weight=0)
    rendered = build_intraday_shadow_email('2026-01-12', {n: decision for n in names}, recipients=['412826313@qq.com']).get_body(preferencelist=('html',)).get_content()
    assert '<pre>' not in rendered
    assert all(x in rendered for x in ('今日候补观察（未买入）', '测试公司', '+3.50%', '09:25→09:45', '归一化分', '09:45成交额', '昨日基因', '板块池', '精选 Top5', '创业板 0只'))
    mark = {'nav': 1.02, 'max_drawdown': .03, 'cash': 900, 'equity': 1020, 'positions': decision['positions']}
    msg = build_eod_shadow_email('2026-01-12', {n: mark for n in names}, recipients=['412826313@qq.com'])
    assert str(msg['Subject']) == '【盘后策略】双模绿灯净值1.0200(+2.00%)'
    body = msg.get_body(preferencelist=('plain',)).get_content()
    assert all(x in body for x in ('MDD%=3.00', '持仓市值=120.00', '600001', *names))
    mark['stock_names'] = {'600001': '测试公司'}
    rendered = build_eod_shadow_email('2026-01-12', {n: mark for n in names}, recipients=['412826313@qq.com']).get_body(preferencelist=('html',)).get_content()
    assert '<pre>' not in rendered and '<table' not in rendered and all(x in rendered for x in ('最大回撤 MDD%', '持仓市值', '测试公司'))
    with pytest.raises(ValueError, match='recipient'):
        build_eod_shadow_email('2026-01-12', {n: mark for n in names}, recipients=['other@example.com'])


@pytest.mark.parametrize('mode', ['intraday', 'eod'])
def test_guardian_mail_failure_retry(tmp_path, monkeypatch, capsys, mode):
    import io
    import sys
    from engine_core.strategy_engine import cli
    from engine_core.report_mailer import SendReceipt
    from engine_core.sentiment_review.adapters import td_reader
    class Reader:
        def __init__(self, config): pass
        def read(self, *args): return []
    monkeypatch.setattr(td_reader, 'TDReader', Reader)
    monkeypatch.setattr(cli, 'update_macro_regime_history', lambda *args, **kwargs: [])
    monkeypatch.setattr(cli, 'load_live_shadow_snapshot', lambda *args, **kwargs: snapshot())
    if mode == 'eod':
        cli.main(['shadow-run', '--trade-date', '2026-01-12', '--td-config', 'cfg', '--shadow-dir', str(tmp_path)])
        capsys.readouterr()
    args = ['guardian-run', '--mode', mode, '--td-config', 'cfg', '--shadow-dir', str(tmp_path), '--email-to', '412826313@qq.com', '--subject-prefix', '[preview]']
    def fail(msg):
        raise RuntimeError('SMTP failed')
    monkeypatch.setattr(cli, 'send_shadow_email', fail)
    monkeypatch.setattr(sys, 'stdin', io.StringIO('{"trade_date":"2026-01-12"}'))
    assert cli.main(args) == 1
    result = json.loads(capsys.readouterr().out)
    assert result['status'] == 'failed' and result['retryable'] and result['email_status'] == 'error'
    def send(msg):
        assert str(msg['To']) == '412826313@qq.com'
        assert str(msg['Subject']).startswith('[preview]')
        return SendReceipt('sent', 1, 123, 0.1, None)
    monkeypatch.setattr(cli, 'send_shadow_email', send)
    monkeypatch.setattr(sys, 'stdin', io.StringIO('{"trade_date":"2026-01-12"}'))
    assert cli.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['email_status'] == 'sent' and result['email_receipt']['recipient_count'] == 1


def test_shadow_sender_uses_local_state_and_enforces_recipient(tmp_path, monkeypatch):
    from email.message import EmailMessage
    from engine_core.strategy_engine import mailer
    from engine_core.report_mailer import SendReceipt
    from types import SimpleNamespace
    monkeypatch.setenv('CORE_DATA_ROOT', str(tmp_path))
    monkeypatch.setattr(mailer.report_mailer, 'load_smtp_config', lambda path: SimpleNamespace(from_addr='sender@example.com'))
    def send(cfg, msg, *, dry_run, state):
        assert not dry_run and state.claim('key', 'sending', 60)
        with pytest.raises(RuntimeError, match='in progress'):
            state.claim('key', 'sending', 60)
        state.set('key', 'sent', 60)
        assert not state.claim('key', 'sending', 60)
        assert state.get('key') == 'sent'
        return SendReceipt('sent', 1, 1, 0, None)
    monkeypatch.setattr(mailer.report_mailer, 'send_message', send)
    msg = EmailMessage()
    msg['To'] = '412826313@qq.com'
    assert mailer.send_shadow_email(msg).status == 'sent'
    msg['Cc'] = 'other@example.com'
    with pytest.raises(ValueError, match='recipient'):
        mailer.send_shadow_email(msg)


def test_macro_series_hysteresis_and_universe():
    from datetime import date, timedelta
    from engine_core.strategy_engine.regime import compute_macro_b1_series
    bars = {}
    for i in range(24):
        day = (date(2026, 1, 1) + timedelta(days=i)).isoformat()
        # Flat warmup initializes BEAR; a broad rise flips BULL. A mixed
        # session holds BULL; a broad fall flips BEAR.
        values = [10] * 10 if i < 20 else [11]*10 if i == 20 else ([12]*5 + [9]*5 if i == 21 else [8]*10)
        bars[day] = {f'60000{j}': {'close': value, 'pre_close': 10} for j, value in enumerate(values)}
        bars[day]['688001'] = {'close': 10000, 'pre_close': 1}
    result = compute_macro_b1_series(bars)
    assert result[19]['macro_state'] == 'BEAR'
    assert result[20]['macro_state'] == 'BULL'
    assert result[21]['macro_state'] == 'BULL'
    assert result[22]['macro_state'] == 'BEAR'
    assert result[20]['n_stocks'] == 10


def test_macro_regime_decisions_and_strict_history(monkeypatch):
    from engine_core.strategy_engine import regime
    seen = []
    def score(raw, history, **kwargs):
        seen.extend(history)
        return {'temperature': raw.get('test_temp'), 'history_n': len(history)}
    monkeypatch.setattr(regime, 'compute_sentiment_temperature', score)
    def decide(state, **raw):
        return regime.MacroB1Regime(True).detect(snapshot(regime_raw={'macro_state': state, **raw}),
            [{'trade_date': '2026-01-11'}, {'trade_date': '2026-01-12'}, {'trade_date': '2026-01-13'}])
    assert decide('BULL', test_temp=40).label == 'BULL'
    for raw in ({'test_temp': 29}, {'live_limit_down': 25}, {'top100_avg_pct': -1.5}):
        assert decide('BULL', **raw).label == 'BULL_EMERGENCY_EXIT'
    assert decide('BEAR', test_temp=44, top100_avg_pct=0).label == 'BEAR_CASH'
    green = decide('BEAR', test_temp=45, top100_avg_pct=0)
    assert (green.label, green.target_exposure, green.max_single_weight) == ('BEAR_GREEN', .3, .06)
    assert decide(None).reasons == ('MISSING_MACRO_STATE',)
    assert all(row['trade_date'] < '2026-01-12' for row in seen)


def test_low_pos_selector_and_registry():
    from engine_core.strategy_engine.selector import LowPos20SectorSelector
    from engine_core.strategy_engine.engine import all_strategy_specs
    active = default_strategy_specs()
    assert [s.name for s in active] == ['b1_dual_green', 'c6_300_ice_pos20_top5', 'dt_s3_seat_follow']
    assert {'main_a_p2', 'main_a_p2_lu_hold'} <= {s.name for s in all_strategy_specs() if not s.enabled}
    themes = [{'theme': 'A', 'pos20_prev': 1, 'up45': 0, 'members': 5},
              {'theme': 'B', 'pos20_prev': 2, 'up45': 100, 'members': 5},
              {'theme': 'C', 'pos20_prev': 3, 'up45': 80, 'members': 5},
              {'theme': 'D', 'pos20_prev': 4, 'up45': 90, 'members': 5}]
    cs = [dict(symbol=s, name='公司', theme='A', pos20_prev=i, ask1=10, av1=1, ret_25=0, ret_45=1)
          for i, s in enumerate(['300001', '301002', '300003', '600001', '000001'])]
    cs.append(dict(symbol='600002', name='公司', theme='A', pos20_prev=-1, ask1=0, av1=1))
    snap = snapshot(themes=themes, candidates=cs, regime_raw={'macro_state': 'BEAR'})
    result = LowPos20SectorSelector().select(snap)
    assert [p[0] for p in result.picks] == ['300001', '301002', '600001', '000001']
    assert result.themes == ('A', 'B', 'C')
    assert LowPos20SectorSelector(prefer_up45_in_bear=True).select(snap).themes == ('B', 'A', 'C')


def test_macro_history_update_is_idempotent_and_asof(tmp_path, monkeypatch):
    from engine_core.strategy_engine import adapters
    from engine_core.sentiment_review.adapters import td_reader
    class Reader:
        def __init__(self, **kwargs): pass
        def read(self, table, start, end):
            return [{'ts': f'2026-05-{i:02}', 'symbol': '600001', 'close': 10+i/10, 'pre_close': 10} for i in range(1, 24)]
    monkeypatch.setattr(td_reader, 'TDReader', Reader)
    path = tmp_path / 'macro_regime_history.jsonl'
    adapters.update_macro_regime_history('cfg', path, '2026-05-12', '2026-05-23')
    before = path.read_bytes()
    adapters.update_macro_regime_history('cfg', path, '2026-05-12', '2026-05-23')
    assert path.read_bytes() == before
    assert RegimeHistoryStore(path).before('2026-05-23')[-1]['trade_date'] == '2026-05-22'


def test_resolve_strategy_specs_config_toggle(tmp_path):
    from engine_core.strategy_engine.engine import resolve_strategy_specs
    cfg = tmp_path / 'strategies.json'
    assert [s.name for s in resolve_strategy_specs(cfg)] == ['b1_dual_green', 'c6_300_ice_pos20_top5', 'dt_s3_seat_follow']
    assert [s.name for s in resolve_strategy_specs()] == ['b1_dual_green', 'c6_300_ice_pos20_top5', 'dt_s3_seat_follow']
    cfg.write_text(json.dumps({
        'b1_low_pos20': {'enabled': True},
        'b1_dual_green': {'enabled': False},
        'baseline_low_pos20': False,
        'main_a_p2': {'enabled': True},
    }), encoding='utf-8')
    assert [s.name for s in resolve_strategy_specs(cfg)] == ['b1_low_pos20', 'main_a_p2']


def test_baseline_low_pos20_is_disabled_and_filtered_by_default(tmp_path):
    from engine_core.strategy_engine.engine import all_strategy_specs, resolve_strategy_specs
    baseline = next(s for s in all_strategy_specs() if s.name == 'baseline_low_pos20')
    assert baseline.enabled is False
    assert 'baseline_low_pos20' not in {s.name for s in resolve_strategy_specs(tmp_path / 'missing.json')}


def test_eod_email_and_daily_summary_include_decision_trace_and_macro(tmp_path):
    from engine_core.strategy_engine.mailer import build_eod_shadow_email, render_daily_summary_md
    marks = {
        'b1_low_pos20': {'nav': 1.0, 'max_drawdown': 0.0, 'cash': 1_000_000.0, 'equity': 1_000_000.0, 'positions': [], 'stock_names': {}},
        'b1_dual_green': {'nav': 1.015, 'max_drawdown': 0.005, 'cash': 700_000.0, 'equity': 1_015_000.0, 'positions': [], 'stock_names': {}},
    }
    intraday = {
        'b1_low_pos20': {'strategy': 'b1_low_pos20', 'regime': {'label': 'BEAR_CASH', 'target_exposure': 0.0, 'metrics': {'macro_state': 'BEAR'}, 'reasons': ['MACRO_BEAR']}, 'selection': {'themes': ['锂矿']}, 'execution': {'trades': []}, 'stock_names': {}},
        'b1_dual_green': {'strategy': 'b1_dual_green', 'regime': {'label': 'BEAR_GREEN', 'target_exposure': 0.3, 'metrics': {'macro_state': 'BEAR', 'temperature': 56.8}, 'reasons': []}, 'selection': {'themes': ['锂矿']}, 'execution': {'trades': [{'side': 'BUY', 'symbol': '002460', 'price': 35.0, 'qty': 1000}]}, 'stock_names': {'002460': '赣锋锂业'}},
    }
    macro = {'trade_date': '2026-11-27', 'macro_state': 'BEAR', 'mkt_ew_ret': 0.0651, 'mkt_ew_idx': 0.7591, 'mkt_ma20': 0.7845, 'above_ma20_pct': 18.05, 'n_stocks': 4604}
    md = render_daily_summary_md('2026-11-27', intraday, marks, macro)
    assert 'BEAR' in md and 'MACRO_BEAR' in md and '002460' not in md and '18.05%' in md
    msg = build_eod_shadow_email('2026-11-27', marks, recipients=['412826313@qq.com'], intraday_decisions=intraday, macro_record=macro)
    assert '明日熊市' in str(msg['Subject'])
    assert all(token not in str(msg['Subject']) for token in ('11-27', 'BEAR', 'BULL', 'NAV='))
    html_body = msg.get_body(preferencelist=('html',)).get_content()
    assert '多策略推导线与仓位' in html_body and 'MACRO_BEAR' in html_body and '002460' not in html_body


def test_shadow_section_and_close_board(tmp_path, monkeypatch):
    import json
    from engine_core.email_board import _render_shadow_strategy_section, render_email_board
    from engine_core.strategy_engine.mailer import build_daily_summary_payload
    monkeypatch.setenv('CORE_DATA_ROOT', str(tmp_path))
    day = '2026-11-27'
    assert _render_shadow_strategy_section(day) == ''
    path = tmp_path / 'shadow_strategies' / 'daily_summary' / (day + '.json')
    path.parent.mkdir(parents=True)
    path.write_text('{broken')
    assert _render_shadow_strategy_section(day) == ''
    decision = {'regime': {'target_exposure': 0, 'label': 'BEAR_CASH', 'reasons': ['MACRO_BEAR']}}
    payload = build_daily_summary_payload(day, {'<test>': decision}, {'<test>': {'nav': 1.02}}, {'macro_state': 'BEAR', 'mkt_ew_ret': .0651})
    path.write_text(json.dumps(payload))
    section = _render_shadow_strategy_section(day)
    assert '&lt;test&gt;' in section and 'MACRO_BEAR → 空仓观望' in section and 'NAV 1.0200 (+2.00%)' in section
    rendered, _ = render_email_board({}, 'close', day)
    assert rendered.index('close-ladder') < rendered.index('close-strategies') < rendered.index('<footer')
    assert len(rendered.encode()) < 40000
    path.write_text('{"strategies": []}')
    assert _render_shadow_strategy_section(day) == ''


def test_auction_clock_order_and_cash():
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    ledger.cash = 500
    ledger.positions = [Position('300001', 50, 10, '2026-01-09', '1')]
    buy = {'300002': {'ap1': 10, 'av1': 1}}
    sell = {'300001': {'bp1': 10, 'bv1': 1}}
    intents = [OrderIntent('BUY', '300002', 1), OrderIntent('SELL', '300001')]
    result = ledger.execute_intraday('2026-01-12', intents, {}, buy_quotes=buy, sell_quotes=sell, buy_before_sell=True)
    assert [t['side'] for t in result['trades']] == ['BUY', 'SELL']
    assert result['trades'][0]['qty'] == 50 and result['cash'] == 500
    result = ledger.execute_intraday('2026-01-13', [OrderIntent('SELL', '300002'), OrderIntent('BUY', '300003', 1)], {},
                                     buy_quotes={'300003': {'ap1': 10, 'av1': 1}}, sell_quotes={'300002': {'bp1': 10, 'bv1': 1}})
    assert [t['side'] for t in result['trades']] == ['SELL', 'BUY']
    assert result['trades'][1]['qty'] == 100


def test_auction_filters_and_ice_regime():
    from engine_core.strategy_engine.selector import ChiNextIceBigDropSelector, HighPosAuctionContSelector
    from engine_core.strategy_engine.regime import BearIceRegime, MacroB1Regime
    candidates = [dict(symbol=f'30000{i}', name='公司', pos20_prev=i, prev_is_lu=False, prev_pct_chg=-5,
                       amt25_yuan=5e7, ask1_3005=10, av1_3005=1, p25=3, p32=3,
                       prev_auc_rank=300, ask1_3205=10, av1_3205=1) for i in range(7)]
    snap = snapshot(auction_candidates=candidates, regime_raw={'macro_state': 'BEAR', 'prev_eod_temp': 25})
    assert len(ChiNextIceBigDropSelector().select(snap).picks) == 5
    assert BearIceRegime().detect(snap).label == MacroB1Regime(allow_bear_ice=True).detect(snap).label == 'BEAR_ICE'
    assert BearIceRegime().detect(replace(snap, regime_raw={'prev_eod_temp': 25.01})).label == 'BEAR_CASH'
    high = dict(candidates[0], pos20_prev=71)
    assert len(HighPosAuctionContSelector().select(replace(snap, auction_candidates=[high])).picks) == 1
    assert not HighPosAuctionContSelector().select(replace(snap, auction_candidates=[dict(high, p32=2.99)])).picks


def test_eod_temperature_midrank_causal_and_rolling():
    from datetime import date, timedelta
    from engine_core.strategy_engine.regime import compute_macro_b1_series
    bars = {}
    for i in range(102):
        day = (date(2026, 1, 1) + timedelta(days=i)).isoformat()
        bars[day] = {'600001': {'close': 10, 'pre_close': 10, 'high': 11, 'low': 9}}
    records = compute_macro_b1_series(bars)
    assert all(r['eod_temp'] is None for r in records[:39])
    assert all(r['eod_temp'] == 50 for r in records[39:])
    changed = dict(bars)
    last = list(bars)[-1]
    changed[last] = {'600001': {'close': 11, 'pre_close': 10, 'high': 11, 'low': 9}}
    revised = compute_macro_b1_series(changed)
    assert revised[:-1] == records[:-1]
    assert revised[-1]['eod_temp'] == pytest.approx(550 / 6)


def test_c6_preopen_selection_and_mail(tmp_path, monkeypatch, capsys):
    import io
    import sys
    from datetime import date, timedelta
    from engine_core.strategy_engine import adapters, cli
    from engine_core.report_mailer import SendReceipt
    from engine_core.sentiment_review.adapters import td_reader
    day = date(2026, 11, 23)
    (tmp_path / 'macro_regime_history.jsonl').write_text('\n'.join(json.dumps(x) for x in [
        {'trade_date': '2026-11-20', 'eod_temp': 25.0},
        {'trade_date': '2026-11-23', 'eod_temp': 99.0}]))
    symbols = [f'300{i:03d}' for i in range(10)] + ['301001', '600001']
    class Reader:
        def __init__(self, config): pass
        def read(self, table, start, end):
            assert table == 'daily_kline' and end == '2026-11-22'
            for i in range(20):
                for n, symbol in enumerate(symbols):
                    close = 9.0 + n * .03
                    if symbol == '300006': close = 12.0
                    if symbol == '300007': close = 9.9
                    yield {'ts': (day - timedelta(days=20-i)).isoformat(), 'symbol': symbol,
                           'close': close, 'pre_close': 10.0, 'high': 15.0, 'low': 8.0}
        def read_ticks(self, trade_date, cut):
            assert (trade_date, cut) == ('2026-11-23', '09:25:00')
            return [{'symbol': s, 'ts': trade_date+' 09:25:00', 'px_milli': 9000,
                     'pc_milli': 10000, 'amt_yuan': 9999999 if s == '300005' else 10000000} for s in symbols]
    monkeypatch.setattr(td_reader, 'TDReader', Reader)
    monkeypatch.setattr(adapters, '_read_names', lambda path: {s: ('ST测试' if s == '300008' else '退市' if s == '300009' else '测试') for s in symbols})
    payload = adapters.load_live_c6_preopen_inputs(day.isoformat(), 'cfg', tmp_path)
    assert payload['macro_as_of'] == '2026-11-20'
    assert [r['symbol'] for r in payload['candidates']] == [f'300{i:03d}' for i in range(5)]
    from engine_core.strategy_engine.market_history import write_preopen_market_history_artifact
    write_preopen_market_history_artifact(
        {'trade_date': day.isoformat(), 'prev_date': '2026-11-20', 'active_monitoring_symbols': ['300000']},
        tmp_path / 'preopen_market_history')
    assert [r['symbol'] for r in adapters.load_live_c6_preopen_inputs(day.isoformat(), 'cfg', tmp_path)['candidates']] == [f'300{i:03d}' for i in range(1, 5)] + ['301001']
    (tmp_path / 'preopen_market_history' / f'{day}.json').unlink()
    sent = []
    def send(msg):
        sent.append(msg)
        return SendReceipt('sent', 1, 123, .1, None)
    monkeypatch.setattr(cli, 'send_shadow_email', send)
    monkeypatch.setattr(sys, 'stdin', io.StringIO('{"trade_date":"2026-11-23"}'))
    args = ['guardian-run', '--mode', 'c6-preopen', '--td-config', 'cfg', '--shadow-dir', str(tmp_path), '--email-to', '412826313@qq.com']
    assert cli.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['email_status'] == 'sent' and result['email_receipt']['recipient_count'] == 1
    msg = sent[0]
    assert str(msg['To']) == '412826313@qq.com' and str(msg['Subject']) == '【09:30 冰点策略】买点5只(测试)'
    for kind in ('plain', 'html'):
        body = msg.get_body(preferencelist=(kind,)).get_content()
        assert '300000' in body and '09:30:05' in body and '不替补' in body
    monkeypatch.setattr(cli, 'send_shadow_email', lambda msg: (_ for _ in ()).throw(RuntimeError('SMTP failed')))
    monkeypatch.setattr(sys, 'stdin', io.StringIO('{"trade_date":"2026-11-23"}'))
    assert cli.main(args) == 1
    assert json.loads(capsys.readouterr().out)['retryable'] is True


def test_c6_preopen_non_ice_and_missing_temperature(tmp_path, monkeypatch, capsys):
    from engine_core.strategy_engine import adapters, cli
    from engine_core.sentiment_review.adapters import td_reader
    path = tmp_path / 'macro_regime_history.jsonl'
    path.write_text(json.dumps({'trade_date': '2026-11-20', 'eod_temp': 30.0}))
    monkeypatch.setattr(td_reader, 'TDReader', lambda **kw: pytest.fail('unexpected TD query'))
    monkeypatch.setattr(cli, 'send_shadow_email', lambda msg: pytest.fail('unexpected email'))
    args = ['c6-preopen', '--trade-date', '2026-11-23', '--td-config', 'cfg', '--shadow-dir', str(tmp_path), '--email-to', '412826313@qq.com']
    assert cli.main(args) == 0
    response = json.loads(capsys.readouterr().out)
    assert response['detail'] == 'skipped_non_ice' and response['prev_eod_temp'] == 30.0
    path.write_text(json.dumps({'trade_date': '2026-11-20', 'eod_temp': None}))
    with pytest.raises(ValueError, match='missing prior eod_temp'):
        adapters.load_live_c6_preopen_inputs('2026-11-23', 'cfg', tmp_path)


def test_market_history_sync_offline():
    from types import SimpleNamespace
    from engine_core.strategy_engine.market_history import run_market_history_sync
    calls = []
    def runner(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout='log\n{"stage":"fetch","n":1}\n{"stage":"apply","n":2}\n', stderr='')
    assert run_market_history_sync(runner=runner)['apply']['n'] == 2
    run_market_history_sync(verify_only=True, from_date='2026-11-01', through_date='2026-11-27', runner=runner)
    assert calls[-1][0][2:] == ['--verify-only', '--from', '2026-11-01', '--through', '2026-11-27']
    with pytest.raises(RuntimeError, match='exit 7'):
        run_market_history_sync(runner=lambda *a, **k: SimpleNamespace(returncode=7, stdout='', stderr='bad'))


def test_preopen_market_history_pit():
    from engine_core.strategy_engine.market_history import load_preopen_market_history
    def row(symbol, start='2026-11-20', end='2026-12-01', first='2026-11-26'):
        return dict(symbol=symbol, period_start_date=start, period_end_date=end, first_request_date=first)
    rows = [row('a'), row('b'), row('c'), row('future', first='2026-11-27'), row('later', first='2026-11-28'), row('a')]
    def query(sql, config):
        assert 'stock_market_history_2026.' in sql
        return rows if 'key_monitoring' in sql else [{'row_count': 2}]
    def load(**kwargs):
        return load_preopen_market_history('2026-11-27', 'cfg', prev_date='2026-11-26', query_fn=query, **kwargs)
    result = load()
    assert result['active_monitoring_symbols'] == ['a', 'b', 'c', 'future']
    assert result['monitoring_windows']['a'] == '11-20~12-01'
    assert 'later' not in result['monitoring_windows']
    assert load(strict_historical_pit=True)['active_monitoring_symbols'] == ['a', 'b', 'c']
    assert result['regulatory_regime'] == 'HIGH_PRESSURE' and result['status'] == 'degraded'
    rows[:] = [row('a'), row('future', first='2026-11-27')]
    assert load()['regulatory_regime'] == 'NORMAL'
    assert load()['active_monitoring_symbols'] == ['a', 'future']
    assert load(strict_historical_pit=True)['active_monitoring_symbols'] == ['a']
    rows.append(row('new', start='2026-11-26', end='2026-11-26'))
    result = load()
    assert result['newly_monitored_symbols'] == ['new'] and result['regulatory_regime'] == 'HIGH_PRESSURE'


def test_guardian_preopen_market_history(tmp_path, monkeypatch, capsys):
    import io
    from engine_core.strategy_engine import cli
    monkeypatch.setattr(cli, 'load_preopen_market_history', lambda day, cfg: {'trade_date': day, 'status': 'degraded'})
    monkeypatch.setattr('sys.stdin', io.StringIO('{"trade_date":"2026-11-27"}'))
    assert cli.main(['guardian-run', '--mode', 'preopen-market-history', '--td-config', 'cfg', '--out-dir', str(tmp_path)]) == 0
    response = json.loads(capsys.readouterr().out)
    assert response['contract'] == 1 and response['status'] == 'ok' and response['retryable'] is False
    assert json.loads((tmp_path / '2026-11-27.json').read_text()) == response['detail']['snapshot']
    assert response['artifacts'] == [str(tmp_path / '2026-11-27.json')]


def test_dt_preopen_artifact_and_seats(tmp_path):
    from engine_core.strategy_engine.market_history import load_preopen_market_history, read_preopen_market_history_artifact, write_preopen_market_history_artifact
    def query(sql, config):
        if 'key_monitoring' in sql: return []
        if 'count(*)' in sql: return [{'row_count': 1}]
        if 'daily_v2' in sql: return [{'symbol': '300001', 'amount_yuan': 100, 'first_reason_net_buy_yuan': 20}]
        assert "2026-11-24" in sql and 'dragon_tiger_seats_v1' in sql
        return [{'symbol': '300001', 'side': 'buy', 'seat_name': '东方证券无锡梁清路'},
                {'symbol': '300001', 'side': 'buy', 'seat_name': '机构专用'},
                {'symbol': '300001', 'side': 'sell', 'seat_name': '华泰证券总部'}]
    assert read_preopen_market_history_artifact(tmp_path, '2026-11-25') is None
    artifact = load_preopen_market_history('2026-11-25', 'cfg', prev_date='2026-11-24', query_fn=query)
    tag = artifact['dt_seat_tags']['300001']
    assert tag['net_buy_ratio'] == .2 and tag['has_premium_buy'] and tag['has_inst_buy'] and tag['has_inst_or_hq_sell']
    write_preopen_market_history_artifact(artifact, tmp_path / 'preopen_market_history')
    assert read_preopen_market_history_artifact(tmp_path, '2026-11-25') == artifact


def test_dt_selection_blacklist_and_sleeve():
    from engine_core.strategy_engine.selector import DragonTigerSeatSelector, ChiNextIceBigDropSelector, HighPosAuctionContSelector
    from engine_core.strategy_engine.engine import all_strategy_specs, StrategyEngine
    from engine_core.strategy_engine.ledger import SingleAccountLedger
    from engine_core.strategy_engine.contracts import MarketSnapshot
    base = dict(name='测试', prev_is_lu=False, in_key_monitoring=False, has_premium_buy=True, has_toxic_buy=False, has_lhasa_buy=False, amt25_yuan=60e6, p25=4, p32=5, prev_auc_rank=1, pos20_prev=80, prev_pct_chg=-6, ask1_3005=10, av1_3005=100, ask1_3205=10, av1_3205=100)
    rows = [dict(base, symbol=s, dt_net_buy_ratio=ratio, in_key_monitoring=blocked) for s, ratio, blocked in [('300001', .3, True), ('300002', .2, False), ('300003', .1, False)]]
    q = {r['symbol']: {'ap1_milli': 10000, 'av1': 100} for r in rows}
    snap = MarketSnapshot('2026-11-25', '2026-11-24', '2026-11-25T09:45:30', {}, [], [], {}, quotes_093005=q, quotes_094500={}, auction_candidates=rows)
    for selector in (DragonTigerSeatSelector(), ChiNextIceBigDropSelector(), HighPosAuctionContSelector()):
        assert '300001' not in [p[0] for p in selector.select(snap).picks]
    spec = next(s for s in all_strategy_specs() if s.name == 'dt_s3_seat_follow')
    ledger = SingleAccountLedger(cost_bps=0)
    result = StrategyEngine(spec, ledger).run_intraday(snap)
    assert [p[0] for p in result['selection']['picks']] == ['300002', '300003']
    assert ledger.cash == 500000 and sum(p.qty * p.cost_basis for p in ledger.positions) == 500000


def test_dt_email_recap(tmp_path):
    from engine_core.strategy_engine.market_history import write_preopen_market_history_artifact
    from engine_core.strategy_engine.mailer import build_intraday_shadow_email, build_eod_shadow_email
    artifact = {'trade_date': '2026-11-25', 'prev_date': '2026-11-24', 'regulatory_regime': 'HIGH_PRESSURE', 'active_monitoring_count': 1, 'newly_monitored_symbols': ['300001'], 'dt_seat_tags': {'300002': {'has_inst_buy': True}}}
    write_preopen_market_history_artifact(artifact, tmp_path / 'preopen_market_history')
    decision = {'regime': {'label': 'AUCTION_ON', 'metrics': {}, 'target_exposure': .5, 'max_single_weight': .5, 'reasons': []}, 'regime_raw': {'preopen_market_history': artifact}, 'selection': {'funnel_counts': {}, 'themes': [], 'picks': [('300002', 1, 10, '竞价')]}, 'execution': {'trades': [], 'cash': 500000}, 'positions': []}
    marks = {'dt_s3_seat_follow': {'nav': 1., 'max_drawdown': 0., 'positions': []}}
    msg = build_intraday_shadow_email('2026-11-25', {'dt_s3_seat_follow': decision}, recipients=['412826313@qq.com'])
    assert '盘前监管与龙虎榜提示' in msg.get_body(preferencelist=('plain',)).get_content() and '机构买入' in msg.get_body(preferencelist=('plain',)).get_content()
    msg = build_eod_shadow_email('2026-11-25', marks, recipients=['412826313@qq.com'], intraday_decisions={'dt_s3_seat_follow': decision}, shadow_dir=tmp_path)
    assert '盘前监管与龙虎榜复盘摘要' in msg.get_body(preferencelist=('plain',)).get_content() and 'dt_s3_seat_follow' in msg.get_body(preferencelist=('plain',)).get_content()


def test_c6_ranks_before_fillability_without_replacement():
    from engine_core.strategy_engine.selector import ChiNextIceBigDropSelector, DragonTigerSeatSelector
    base = dict(name='公司', prev_is_lu=False, in_key_monitoring=False, prev_pct_chg=-6,
                amt25_yuan=20_000_000, ask1_3005=10, av1_3005=1,
                has_premium_buy=True, has_toxic_buy=False, has_lhasa_buy=False, p25=0)
    rows = [dict(base, symbol=f'30000{i}', pos20_prev=i, dt_net_buy_ratio=10-i) for i in range(6)]
    rows[0]['ask1_3005'] = 0
    rows[1]['av1_3005'] = 0
    rows[2]['ask1_3005'] = None
    snap = snapshot(auction_candidates=rows)
    assert [p[0] for p in ChiNextIceBigDropSelector().select(snap).picks] == ['300003', '300004']
    assert DragonTigerSeatSelector().select(snap).picks == ()


def test_backtest_real_trade_only_cache_quotes():
    from pathlib import Path
    from engine_core.strategy_engine.adapters import _cached_backtest_ticks
    root = Path('/home/exedev/.gemini/antigravity-cli/brain/f89032ec-0e19-4db7-8677-dc3be54da3f1/scratch/loader_cache')
    if not root.is_dir():
        pytest.skip('C1583 real cache unavailable')
    rows = _cached_backtest_ticks(root, '2026-09-03', '09:45:30')
    assert rows
    row = next(r for r in rows.values() if r.get('px_milli') and r.get('vol_units'))
    assert row['ap1_milli'] == row['px_milli'] and row['bp1_milli'] == row['px_milli']
    assert row['av1'] == row['vol_units'] and row['bv1'] == row['vol_units']


@pytest.mark.parametrize('cut,target', [
    ('09:25:00', '092505'), ('09:25:05', '092505'),
    ('09:30:00', '093000'), ('09:30:05', '093000'),
    ('09:31:00', '093100'), ('09:31:30', '093100'),
    ('09:32:00', '093200'), ('09:32:05', '093200'),
    ('09:35:00', '093500'), ('09:45:00', '094530'), ('09:45:30', '094530'),
])
def test_backtest_real_cache_cut_mapping(cut, target):
    from pathlib import Path
    from engine_core.strategy_engine.adapters import _cached_backtest_ticks
    root = Path('/home/exedev/.gemini/antigravity-cli/brain/f89032ec-0e19-4db7-8677-dc3be54da3f1/scratch/loader_cache')
    if not root.is_dir():
        pytest.skip('C1584 real cache unavailable')
    rows = _cached_backtest_ticks(root, '2026-09-03', cut)
    expected = _cached_backtest_ticks(root, '2026-09-03', f'{target[:2]}:{target[2:4]}:{target[4:]}')
    assert rows and rows == expected
    row = next(r for r in rows.values() if r.get('px_milli') and r.get('vol_units'))
    assert row['ap1_milli'] == row['bp1_milli'] == row['px_milli']
    assert row['av1'] == row['bv1'] == row['vol_units']


def test_backtest_missing_cache_fails_closed(tmp_path):
    from engine_core.strategy_engine.adapters import _cached_backtest_ticks
    with pytest.raises(FileNotFoundError, match='2026-10-08_092505'):
        _cached_backtest_ticks(tmp_path, '2026-10-08', '09:25:00')


@pytest.mark.live
def test_retrospective_backtest_real_cache_boundary(monkeypatch):
    """C1585: archived observations are usable only in retrospective backfills."""
    import os
    from pathlib import Path
    from engine_core.strategy_engine import adapters
    from engine_core.sentiment_review.adapters.kaipan_cache import load_kaipan_cache, parse_historical_cohorts

    root = Path('/home/exedev/.gemini/antigravity-cli/brain/f89032ec-0e19-4db7-8677-dc3be54da3f1/scratch')
    dataset = root / 'sentiment_review_real_129d_v3_pit.pkl.gz'
    cache = root / 'kaipan_hist_cache'
    ticks = root / 'loader_cache'
    config = os.environ.get('TD_CONFIG')
    if not (dataset.is_file() and cache.is_dir() and ticks.is_dir() and config):
        pytest.skip('C1585 real inputs or TD_CONFIG unavailable')
    data = adapters.load_dataset(dataset)
    day = next(row for row in data['intraday'] if row['trade_date'] == '2026-07-01')
    monkeypatch.setattr(adapters, 'load_dataset', lambda _: {'intraday': [day]})
    records = load_kaipan_cache(cache)
    previous = next(r for r in records if r['trade_date'] == '2026-06-30' and r.get('his_bans'))
    assert previous not in adapters._cache_available_by([previous], '2026-07-01T09:25:00+08:00')
    cohorts = parse_historical_cohorts(previous)
    from engine_core.strategy_engine import resonance
    build = resonance.build_resonance_candidates
    def checked_build(bars, dates, records, auction, **kwargs):
        assert records and all(r.get('trade_date') in dates for r in records)
        return build(bars, dates, records, auction, **kwargs)
    monkeypatch.setattr(resonance, 'build_resonance_candidates', checked_build)
    snap = adapters.load_backtest_snapshots(dataset, config, cache, cache_dir=ticks)[0]
    assert any(c['prev_streak'] and c['prev_streak'] == cohorts['official_streaks'].get(c['symbol']) for c in snap.candidates)
    assert any(c['prev_broken'] == 1 and c['symbol'] in cohorts['official_broken_symbols'] for c in snap.candidates)
    assert snap.resonance_candidates
    assert all('prev_upper_shadow' in c and 'platform_high' in c and 'is_breakout' in c
               and 'prev_amt_yuan' in c for c in snap.resonance_candidates)
    from engine_core.strategy_engine.resonance import SoloUpperShadowBreakoutSelector
    solo_selection = SoloUpperShadowBreakoutSelector().select(snap)
    assert len(solo_selection.picks) <= 2
    print(f'solo_candidates={len(snap.resonance_candidates)} solo_selected={len(solo_selection.picks)}')
    assert all('active_leader' in c and 'second_leader' in c and 'theme_follower' in c
               for c in snap.resonance_candidates)
    from engine_core.strategy_engine.resonance import ThemeSuccessionResonanceSelector
    selection = ThemeSuccessionResonanceSelector().select(snap)
    by_symbol = {c['symbol']: c for c in snap.resonance_candidates}
    for symbol, *_ in selection.picks:
        c = by_symbol[symbol]
        assert c['leader_auc_gap'] is None or c['leader_auc_gap'] > -9
        assert c['p25'] > 0 and c['amt25_yuan'] > c['prev_amt25_yuan'] > 0
    print(f"succession_candidates={sum(bool(c['is_succession']) for c in snap.resonance_candidates)} selected={len(selection.picks)}")
    print(f"real_window={snap.trade_date} previous={snap.prior_trade_date} streak_candidates={sum(bool(c['prev_streak']) for c in snap.candidates)} broken_candidates={sum(c['prev_broken'] == 1 for c in snap.candidates)} resonance_candidates={len(snap.resonance_candidates)}")


def test_solo_upper_shadow_breakout_selector():
    from engine_core.strategy_engine.resonance import SoloUpperShadowBreakoutSelector
    selector = SoloUpperShadowBreakoutSelector(top_k=2)

    # Positive case: Main board stock with upper shadow, platform breakout, high turnover
    valid_c = {
        'symbol': '600549', 'name': '厦门钨业', 'prev_upper_shadow': 0.038,
        'platform_high': 20.0, 'is_breakout': True, 'prev_amt_yuan': 3e8,
        'p25': 4.5, 'amt25_yuan': 1.5e7, 'price25': 20.5,
        'leader_auc_gap': 2.0, 'in_key_monitoring': False,
    }
    # Rejection 1: Nuclear limit-down leader
    nuclear_c = dict(valid_c, symbol='600001', leader_auc_gap=-9.5)
    # Rejection 2: Illiquid turnover < 1.5亿
    illiquid_c = dict(valid_c, symbol='600002', prev_amt_yuan=5e7)
    # Rejection 3: Inadequate upper shadow < 3.5%
    small_shd_c = dict(valid_c, symbol='600003', prev_upper_shadow=0.02)
    # Rejection 4: Not breakout
    no_breakout_c = dict(valid_c, symbol='600004', is_breakout=False)

    snap = snapshot(resonance_candidates=[valid_c, nuclear_c, illiquid_c, small_shd_c, no_breakout_c])
    res = selector.select(snap)
    assert len(res.picks) == 1
    assert res.picks[0][0] == '600549'
    assert res.picks[0][1] == 4.5



def test_preopen_deviation_integration_real_fixture(monkeypatch):
    import gzip
    import json
    from pathlib import Path
    from engine_core.sentiment_review.factors import abnormal_deviation
    from engine_core.strategy_engine.market_history import load_preopen_market_history
    fixture = Path('tests/fixtures/real/core_artifacts/c522/daily_kline/2026-10-23/formal/rows.jsonl.gz')
    with gzip.open(fixture, 'rt') as stream:
        bars = [json.loads(line) for line in stream]
    seen = []
    def query(sql, config):
        if 'daily_kline' in sql:
            assert "2026-10-24" in sql
            return [dict(bar, ts='2026-10-23 00:00:00') for bar in bars] + [dict(bars[0], ts='2026-10-24 00:00:00')]
        if 'count(*)' in sql:
            return [{'row_count': 1}]
        return []
    def compute(bars):
        seen.extend(bars)
        return {'2026-10-23': {'sev_pos_trigger_count': 3, 'sev_pos_trigger_symbols': ['300001', '302132', '689009'], 'high_board_crowd_alert': True, 'benchmark_mode': 'board_ew_proxy'}}
    monkeypatch.setattr(abnormal_deviation, 'compute_abnormal_deviation_series', compute)
    result = load_preopen_market_history('2026-10-26', 'cfg', prev_date='2026-10-23', query_fn=query)
    assert result['prev_daily_kline_count'] == len({bar['symbol'] for bar in bars}) >= 3000
    assert seen == ['2026-10-23']
    assert result['sev_pos_trigger_count'] == 3 and result['high_board_crowd_alert'] is True
    assert result['sev_pos_trigger_times'] == {'300001': '10-23', '302132': '10-23', '689009': '10-23'}
    assert result['regulatory_regime'] == 'HIGH_PRESSURE'
    from engine_core.strategy_engine.mailer import _preopen_summary
    summary = '\n'.join(_preopen_summary(result, {}))
    assert '3家' in summary and '302132' in summary and '高标退潮预警' in summary


@pytest.mark.parametrize('unbuyable_field', ['ask1_3205', 'av1_3205'])
def test_high_pos_crowd_alert_does_not_replace_unbuyable(unbuyable_field):
    from engine_core.strategy_engine.selector import HighPosAuctionContSelector
    base = dict(name='公司', pos20_prev=80, p25=4, p32=5,
                prev_auc_rank=1, ask1_3205=10, av1_3205=100)
    rows = [dict(base, symbol='600001', amt25_yuan=7e7),
            dict(base, symbol='600002', amt25_yuan=6e7)]
    rows[0][unbuyable_field] = 0
    snap = snapshot(auction_candidates=rows, regime_raw={
        'preopen_market_history': {'high_board_crowd_alert': True}})
    assert not HighPosAuctionContSelector().select(snap).picks


def test_high_pos_crowd_alert_limits_first_rank():
    from engine_core.strategy_engine.selector import HighPosAuctionContSelector
    base = dict(name='公司', pos20_prev=80, amt25_yuan=6e7, p25=4, p32=5,
                prev_auc_rank=1, ask1_3205=10, av1_3205=100)
    rows = [dict(base, symbol='600001'), dict(base, symbol='600002', amt25_yuan=7e7)]
    selector = HighPosAuctionContSelector()
    normal = selector.select(snapshot(auction_candidates=rows))
    alert = selector.select(snapshot(auction_candidates=rows, regime_raw={
        'preopen_market_history': {'high_board_crowd_alert': True}}))
    assert [p[0] for p in normal.picks] == ['600002', '600001']
    assert alert.picks == normal.picks[:1]


def test_preopen_incomplete_daily_kline_degrades():
    import gzip
    from pathlib import Path
    from engine_core.strategy_engine.market_history import load_preopen_market_history
    fixture = Path('tests/fixtures/real/core_artifacts/c522/daily_kline/2026-10-23/formal/rows.jsonl.gz')
    with gzip.open(fixture, 'rt') as stream:
        bar = json.loads(next(stream))
    def query(sql, config):
        if 'daily_kline' in sql:
            return [dict(bar, ts='2026-10-23 00:00:00')]
        if 'count(*)' in sql:
            return [{'row_count': 1}]
        return []
    result = load_preopen_market_history('2026-10-26', 'cfg', prev_date='2026-10-23', query_fn=query)
    assert result['prev_daily_kline_count'] == 1
    assert result['status'] == 'degraded'
    assert result['high_board_crowd_alert'] is None
    assert result['sev_pos_trigger_count'] in (None, 0)


def test_preopen_and_open_email_brake_alert():
    from engine_core.strategy_engine.mailer import build_auction_preopen_email, build_v1_open_email, RECIPIENT
    payload = {'prev_eod_temp': 30, 'sev_pos_trigger_count': 4,
               'sev_pos_trigger_symbols': ['600001', '600002'], 'high_board_crowd_alert': True}
    msg = build_auction_preopen_email('2026-12-01', payload, recipients=[RECIPIENT])
    assert str(msg['Subject']) == '【09:26 竞价策略】无买点观望'
    for text in (msg.get_body(preferencelist=('plain',)).get_content(),
                 msg.get_body(preferencelist=('html',)).get_content()):
        assert '偏离撞线 4家（本地测算）' in text
        assert '刹车片' in text
    assert '600001' in msg.get_body(preferencelist=('plain',)).get_content()
    msg = build_v1_open_email('2026-12-01', payload, recipients=[RECIPIENT])
    for part in ('plain', 'html'):
        assert '刹车片' in msg.get_body(preferencelist=(part,)).get_content()


def test_preopen_email_brake_no_alert_and_missing_count():
    from engine_core.strategy_engine.mailer import build_auction_preopen_email, RECIPIENT
    def body(payload):
        return build_auction_preopen_email('2026-12-01', payload, recipients=[RECIPIENT]).get_body(preferencelist=('plain',)).get_content()
    assert '监管' not in body({'sev_pos_trigger_count': 0, 'high_board_crowd_alert': False})
    assert '监管' not in body({'sev_pos_trigger_count': 0})
    assert '偏离撞线 未知' in body({'high_board_crowd_alert': True})
    assert '监管偏离撞线' not in body({})


@pytest.mark.parametrize('enabled', [False, True])
def test_live_email_inputs_forward_brake_fields(monkeypatch, tmp_path, enabled):
    from types import SimpleNamespace
    from engine_core.strategy_engine import adapters, engine, market_history, resonance
    from engine_core.sentiment_review.adapters import td_reader
    artifact = {'newly_monitored_symbols': ['600001'], 'sev_pos_trigger_count': 4,
                'sev_pos_trigger_symbols': ['600002'], 'high_board_crowd_alert': True,
                'sev_pos_trigger_times': {'600002': '11-30'}, 'monitoring_windows': {'600001': '12-01~12-14'},
                'near_severe_symbols': ['600003'], 'near_severe_rooms': {'600003': 8.5}}
    monkeypatch.setattr(td_reader, 'TDReader', lambda **kwargs: SimpleNamespace(read=lambda *args: []))
    monkeypatch.setattr(adapters, '_bars', lambda *args: {'2026-11-30': {}})
    monkeypatch.setattr(adapters, '_ticks', lambda *args: {'600001': {}})
    monkeypatch.setattr(adapters, '_ticks_after', lambda *args: adapters._ticks(*args[:3]))
    monkeypatch.setattr(adapters, '_read_names', lambda *args: {'600001': '名称一', '600002': '名称二', '600003': '名称三'})
    monkeypatch.setattr(adapters, '_auction_candidates', lambda *args: [])
    monkeypatch.setattr(resonance, 'build_resonance_candidates', lambda *args, **kwargs: [])
    monkeypatch.setattr(market_history, 'read_preopen_market_history_artifact', lambda *args: artifact)
    monkeypatch.setattr(engine.RegimeHistoryStore, 'before', lambda *args: [{'trade_date': '2026-11-30', 'eod_temp': 30}])
    spec = SimpleNamespace(name='v1_h3_cont_2m', selector=SimpleNamespace(select=lambda snap: SimpleNamespace(picks=[])))
    monkeypatch.setattr(engine, 'resolve_strategy_specs', lambda *args: [spec] if enabled else [])
    auction = adapters.load_live_auction_preopen_inputs('2026-12-01', 'cfg', tmp_path)
    assert {key: auction[key] for key in artifact} == artifact
    opening = adapters.load_live_v1_open_inputs('2026-12-01', 'cfg', tmp_path)
    assert opening['enabled'] is enabled
    assert opening['sev_pos_trigger_count'] == 4 and opening['high_board_crowd_alert'] is True
    assert opening['sev_pos_trigger_times'] == artifact['sev_pos_trigger_times']
    assert opening['monitoring_windows'] == artifact['monitoring_windows']
    assert opening['near_severe_symbols'] == auction['near_severe_symbols'] == ['600003']
    assert opening['near_severe_rooms'] == auction['near_severe_rooms'] == {'600003': 8.5}
    assert opening['symbol_names']['600003'] == auction['symbol_names']['600003'] == '名称三'
    assert auction['symbol_names']['600002'] == opening['symbol_names']['600002'] == '名称二'
    assert auction['symbol_names']['600001'] == opening['symbol_names']['600001'] == '名称一'


def test_c1596_mobile_cards_and_named_regulatory_symbols():
    from engine_core.strategy_engine.mailer import build_auction_preopen_email, _preopen_summary, RECIPIENT
    payload = {'prev_eod_temp': 75.8, 'total_picks': 1, 'sev_pos_trigger_count': 1,
               'sev_pos_trigger_symbols': ['002771'], 'symbol_names': {'002771': '真视通'},
               'high_board_crowd_alert': True, 'strategies': [{'name': 'c6_300_ice_pos20_top5',
               'status': 'buy', 'reason': '低位', 'picks': [{'symbol': '301316', 'name': '慧博云通',
               'price25': 10, 'p25': 2, 'amt25_yuan': 10000}]}]}
    msg = build_auction_preopen_email('2026-12-01', payload, recipients=[RECIPIENT])
    body = msg.get_body(preferencelist=('html',)).get_content()
    assert str(msg['Subject']) == '【09:26 竞价策略】冰点买点1只(慧博云通)'
    assert str(msg['Subject']) not in body
    assert '002771 真视通' in body
    assert '002771 真视通' in '\n'.join(_preopen_summary(payload, {}))
    assert 'font-size:15px' in body and 'max-width:600px' in body
    assert '<table' not in body


def test_c1596_c6_and_v1_cards():
    from engine_core.strategy_engine.mailer import build_c6_preopen_email, build_v1_open_email, RECIPIENT
    pick = {'symbol': '301316', 'name': '慧博云通', 'price25': 10, 'price32': 11,
            'p25': 2, 'p32': 3, 'amt25_yuan': 10000, 'pos20_prev': 0.2, 'prev_pct_chg': -5}
    c6 = build_c6_preopen_email('2026-12-01', {'prev_eod_temp': 20, 'candidates': [pick]}, recipients=[RECIPIENT])
    v1 = build_v1_open_email('2026-12-01', {'picks': [pick], 'high_board_crowd_alert': True}, recipients=[RECIPIENT])
    for msg in (c6, v1):
        body = msg.get_body(preferencelist=('html',)).get_content()
        assert '301316 慧博云通' in body and 'font-size:15px' in body and '<table' not in body
        assert '买入' in body and '退出' in body
    assert str(c6['Subject']) == '【09:30 冰点策略】买点1只(慧博云通)' and str(c6['Subject']) not in c6.get_body(preferencelist=('html',)).get_content()
    assert '刹车片' in v1.get_body(preferencelist=('html',)).get_content()


def test_c1597_compact_email_layout():
    from engine_core.strategy_engine.mailer import build_auction_preopen_email, build_c6_preopen_email, build_v1_open_email, RECIPIENT
    pick = {'symbol': '002771', 'name': '真视通', 'price25': 10, 'p25': 2, 'amt25_yuan': 10000}
    payload = {'prev_eod_temp': 20, 'is_ice': True, 'regulatory_regime': 'HIGH',
               'active_monitoring_count': 3, 'total_picks': 1, 'high_board_crowd_alert': True,
               'sev_pos_trigger_count': 1, 'sev_pos_trigger_symbols': ['002771'],
               'symbol_names': {'002771': '真视通'}, 'strategies': [
                   {'name': 'c6_300_ice_pos20_top5', 'status': 'buy', 'reason': '低位', 'picks': [pick]}]}
    body = build_auction_preopen_email('2026-12-01', payload, recipients=[RECIPIENT]).get_body(preferencelist=('html',)).get_content()
    for expected in ('@media', 'display:flex', '冰点门控: 已激活', '刹车片', '002771 真视通', '冰点20cm大跌抄底', '触发1只', '09:30-09:32'):
        assert expected in body
    assert 'sender-info' not in body and RECIPIENT not in body
    empty = build_auction_preopen_email('2026-12-01', {}, recipients=[RECIPIENT]).get_body(preferencelist=('html',)).get_content()
    assert '无买点 ｜ 策略未触发' in empty and 'dashed' in empty
    for msg in (build_c6_preopen_email('2026-12-01', {'candidates': [pick]}, recipients=[RECIPIENT]),
                build_v1_open_email('2026-12-01', {'picks': [pick]}, recipients=[RECIPIENT])):
        content = msg.get_body(preferencelist=('html',)).get_content()
        assert '@media' in content and '002771 真视通' in content and '买入' in content and '退出' in content


def test_c1598_brake_time_labels():
    from engine_core.strategy_engine.mailer import build_auction_preopen_email, build_v1_open_email, RECIPIENT
    payload = {'active_monitoring_count': 1, 'active_monitoring_symbols': ['002771'],
               'sev_pos_trigger_count': 1, 'sev_pos_trigger_symbols': ['002771'],
               'symbol_names': {'002771': '真视通'}, 'sev_pos_trigger_times': {'002771': '11-30'},
               'monitoring_windows': {'002771': '12-01~12-14'}, 'high_board_crowd_alert': True}
    for builder in (build_auction_preopen_email, build_v1_open_email):
        for part in ('plain', 'html'):
            text = builder('2026-12-01', payload, recipients=[RECIPIENT]).get_body(preferencelist=(part,)).get_content()
            assert '真监管 · 重点监控 1只' in text
            assert '002771 真视通 12-01~12-14' in text
            assert '偏离撞线 1家（本地测算）' in text
            assert '002771 真视通 11-30' in text


def test_c1598_monitoring_window_precedes_trigger_date(monkeypatch):
    from engine_core.strategy_engine import market_history
    monkeypatch.setattr(market_history, '_preopen_deviation', lambda *args: {
        'sev_pos_trigger_count': 2, 'sev_pos_trigger_symbols': ['002771', '600001'],
        'high_board_crowd_alert': True, 'prev_daily_kline_count': 3000})
    def query(sql, config):
        if 'key_monitoring' in sql:
            return [{'symbol': '002771', 'period_start_date': '2026-12-01',
                     'period_end_date': '2026-12-14', 'first_request_date': '2026-11-30'}]
        return [{'row_count': 1}] if 'count(*)' in sql else []
    result = market_history.load_preopen_market_history('2026-12-01', 'cfg', prev_date='2026-11-30', query_fn=query)
    assert result['monitoring_windows'] == {'002771': '12-01~12-14'}
    assert result['sev_pos_trigger_times'] == {'002771': '11-30', '600001': '11-30'}


def test_c1599_short_subjects_and_preopen_gate():
    from engine_core.strategy_engine.mailer import (RECIPIENT, build_auction_preopen_email,
        build_c6_preopen_email, build_v1_open_email)
    picks = [{'symbol': '300001', 'name': '慧博云通'}, {'symbol': '300002', 'name': '拓斯达'}]
    msg = build_v1_open_email('2026-12-01', {'picks': picks}, recipients=[RECIPIENT])
    assert str(msg['Subject']) == '【09:32 开盘策略】买点2只(慧博云通/拓斯达)'
    payload = {'prev_eod_temp': 75.8, 'is_ice': False, 'strategies': [], 'total_picks': 0}
    msg = build_auction_preopen_email('2026-12-01', payload, recipients=[RECIPIENT])
    assert str(msg['Subject']) == '【09:26 竞价策略】无买点观望'
    html = msg.get_body(preferencelist=('html',)).get_content()
    assert '冰点门控: 未触发 (非冰点)' in html and '昨收温度 ·' not in html and '监管状态' not in html
    msg = build_c6_preopen_email('2026-12-01', {'candidates': picks, 'is_ice': True, 'high_board_crowd_alert': True, 'sev_pos_trigger_count': 4}, recipients=[RECIPIENT])
    assert str(msg['Subject']) == '【09:30 冰点策略】买点2只(慧博云通/拓斯达)'
    assert '冰点门控: 已激活' in msg.get_body(preferencelist=('html',)).get_content()
    msg = build_c6_preopen_email('2026-12-09', {'candidates': picks, 'active_monitoring_count': 3}, recipients=[RECIPIENT], subject_prefix='[preview]')
    assert str(msg['Subject']) == '[preview] 【09:30 冰点策略】买点2只(慧博云通/拓斯达) · 监管3家'
    assert '12-09' not in str(msg['Subject'])


def test_c1601_near_severe_and_empty_render():
    from engine_core.strategy_engine.mailer import build_auction_preopen_email, RECIPIENT
    payload = {'near_severe_symbols': ['002771'], 'near_severe_rooms': {'002771': 8.5},
               'symbol_names': {'002771': '真视通'}}
    msg = build_auction_preopen_email('2026-12-01', payload, recipients=[RECIPIENT])
    body = msg.get_body(preferencelist=('html',)).get_content()
    assert '临近冲线: 002771 真视通(余+8.5%)' in body
    assert '真监管 ·' not in body and '偏离撞线' not in body
    assert '无买点 ｜ 策略未触发' in body
    empty = build_auction_preopen_email('2026-12-01', {}, recipients=[RECIPIENT]).get_body(preferencelist=('html',)).get_content()
    assert 'core-block' not in empty and '监管' not in str(build_auction_preopen_email('2026-12-01', {}, recipients=[RECIPIENT])['Subject'])


def test_live_monitoring_fn_merges_only_when_not_strict_pit(monkeypatch):
    from engine_core.strategy_engine import market_history
    monkeypatch.setattr(market_history, '_preopen_deviation', lambda *args: {
        'sev_pos_trigger_count': 0, 'sev_pos_trigger_symbols': [],
        'high_board_crowd_alert': False, 'prev_daily_kline_count': 3000})
    def query(sql, config):
        if 'key_monitoring' in sql:
            return []
        return [{'row_count': 1}] if 'count(*)' in sql else []
    live = lambda: [{'symbol': '002242', 'period_start_date': '2026-12-01',
                     'period_end_date': '2026-12-14', 'first_request_date': '2026-12-01'}]
    res_live = market_history.load_preopen_market_history('2026-12-01', 'cfg', prev_date='2026-11-30',
                                                        query_fn=query, live_monitoring_fn=live)
    assert res_live['active_monitoring_symbols'] == ['002242']
    assert res_live['monitoring_windows'] == {'002242': '12-01~12-14'}
    res_pit = market_history.load_preopen_market_history('2026-12-01', 'cfg', prev_date='2026-11-30',
                                                       query_fn=query, strict_historical_pit=True, live_monitoring_fn=live)
    assert res_pit['active_monitoring_symbols'] == []


def test_c1626_ice_low_vol_selector_boundaries():
    from engine_core.strategy_engine.selector import ExtremeIceLowVol45Selector
    from engine_core.strategy_engine.regime import BearIceRegime
    base = dict(name='公司', pos20_prev=30., vol_ratio_5d=1., prev_amt_yuan=5e7,
                ret_25=-5., ret_45=-4., ask1=10., av1=1, in_key_monitoring=False)
    valid = [dict(base, symbol=s, pos20_prev=p) for s, p in [('600001', 10), ('300001', 5), ('301001', 5), ('000001', 30)]]
    invalid = [dict(base, symbol='600099', **kw) for kw in [
        {'name': 'ST公司'}, {'name': '退市'}, {'name': 'N新股'}, {'in_key_monitoring': True},
        {'pos20_prev': 30.1}, {'pos20_prev': None}, {'vol_ratio_5d': 1.01}, {'vol_ratio_5d': None},
        {'prev_amt_yuan': 49999999}, {'prev_amt_yuan': None}, {'ret_25': -5.01}, {'ret_25': 0},
        {'ret_25': None}, {'ret_45': -5.}, {'ret_45': None}, {'ask1': 0}, {'av1': 0}]]
    invalid.append(dict(base, symbol='688001'))
    result = ExtremeIceLowVol45Selector().select(snapshot(candidates=valid + invalid))
    assert [p[0] for p in result.picks] == ['300001', '301001', '600001']
    assert all('vr5' in e['reason'] and 'ret25' in e['reason'] for e in result.evidence)
    assert BearIceRegime().detect(snapshot(regime_raw={'prev_eod_temp': 25})).target_exposure > 0
    assert BearIceRegime().detect(snapshot(regime_raw={'prev_eod_temp': 25.01})).target_exposure == 0


def test_c1626_snapshot_fields_and_compact_email():
    from engine_core.strategy_engine.adapters import _candidates, _ice_fields
    from engine_core.strategy_engine.engine import all_strategy_specs
    from engine_core.strategy_engine.mailer import build_intraday_shadow_email, RECIPIENT
    dates = [f'2026-01-0{i}' for i in range(1, 7)]
    bars = {d: {'600001': {'volume_shares': 100, 'amount_yuan': 5e7}} for d in dates}
    t25 = {'600001': {'px_milli': 9500, 'pc_milli': 10000}}
    t45 = {'600001': {'px_milli': 9700, 'pc_milli': 10000, 'ap1_milli': 9700, 'av1': 1}}
    rows = _candidates({}, {'600001': '公司'}, t25, t45, {}, [])
    _ice_fields(rows, bars, dates, t45, {'active_monitoring_symbols': ['600001']})
    assert len(rows) == 1 and rows[0]['theme'] is None
    assert rows[0]['vol_ratio_5d'] == 1 and rows[0]['prev_amt_yuan'] == 5e7
    assert rows[0]['in_key_monitoring'] is True and rows[0]['ice_ask1'] == 9.7 and rows[0]['ice_av1'] == 1
    assert abs(rows[0]['ice_ret_45'] + 3) < 1e-9
    spec = next(s for s in all_strategy_specs() if s.name == 'c6_ice_low_vol_45')
    assert spec.buy_quotes_attr == spec.sell_quotes_attr == 'quotes_094500'
    decision = {'regime': {'label': 'BEAR_ICE', 'target_exposure': .5, 'metrics': {}},
                'selection': {'themes': [], 'funnel_counts': {}},
                'execution': {'cash': 900, 'trades': [{'side': 'BUY', 'symbol': '600001', 'qty': 10, 'price': 10, 'fee': 1}]},
                'positions': [], 'stock_names': {'600001': '公司'}}
    msg = build_intraday_shadow_email('2026-01-12', {spec.name: decision}, recipients=[RECIPIENT])
    body = msg.get_body(preferencelist=('html',)).get_content()
    assert '极冰企稳' in str(msg['Subject']) and '极冰企稳' in body and '600001' in body


def test_td_limit_up_cache_conversion_and_missing_dates():
    from engine_core.strategy_engine import adapters
    from engine_core.strategy_engine.resonance import build_resonance_candidates, SoloUpperShadowBreakoutSelector
    from types import SimpleNamespace
    dates = [f'2026-11-{d:02}' for d in range(23, 30)]
    class Reader:
        def read(self, dataset, start, end):
            assert dataset == 'limit_up_detail' and start == dates[0]
            return [{'trade_date': d, 'symbol': s, 'name': s, 'lb_days': streak, 'theme': '芯片', 'available_at': None}
                    for d in (dates[-2], dates[-1]) for s, streak in [('600001', 2), ('600002', 1)]]
    cache, source = adapters._resonance_cache(Reader(), [], dates, '2026-12-01')
    assert source == 'td_limit_up_detail'
    bars = {d: {'600002': {'volume_shares': 100}} for d in dates}
    candidates = build_resonance_candidates(bars, dates, cache, {'600002': {'p25': 4, 'amt25_yuan': 100}}, include_theme_followers=True)
    assert [c['symbol'] for c in candidates] == ['600002']
    candidates[0].update(prev_amt_yuan=2e8, is_breakout=True, prev_upper_shadow=.04)
    assert SoloUpperShadowBreakoutSelector().select(SimpleNamespace(resonance_candidates=candidates)).picks[0][0] == '600002'
    _, source = adapters._resonance_cache(Reader(), [], dates + ['2026-12-01'], '2026-12-02')
    assert source == 'degraded_missing_limit_up'
    class LateReader:
        def read(self, *args):
            return [{'trade_date': dates[-1], 'symbol': '600003', 'lb_days': 1,
                     'available_at': '2026-12-01T09:26:00+08:00'}]
    kept = dict(cache[0], available_at='2026-11-30T08:00:00+08:00')
    result, source = adapters._resonance_cache(LateReader(), [kept], dates, '2026-12-01')
    assert source == 'degraded_missing_limit_up'
    assert result == [kept]


def test_summary_empty_auction_and_settled_positions():
    from engine_core.strategy_engine.mailer import build_daily_summary_payload
    name = 'dt_s3_seat_follow'
    decisions = {name: {'regime': {'label': 'AUCTION_ON', 'target_exposure': 0.5},
                        'selection': {'picks': []}, 'execution': {'trades': []}}}
    result = build_daily_summary_payload('2026-12-08', decisions)['strategies'][0]
    assert result['exposure_pct'] == 0
    assert result['derivation'] == 'AUCTION_ON 竞价信号 → 无候选(空仓观望)'
    assert result['positions'] is None


def test_compact_warning_missing_symbol_names():
    from engine_core.strategy_engine.mailer import _compact_warning
    payload = {'active_monitoring_count': 1, 'active_monitoring_symbols': ['000001'],
               'sev_pos_trigger_symbols': ['000002'], 'near_severe_symbols': ['000003'],
               'near_severe_rooms': {'000003': 1.0}}
    rendered = _compact_warning(payload)
    assert '未知' not in rendered
    assert all(symbol in rendered for symbol in payload['active_monitoring_symbols'])
    assert '000003' in rendered


def test_close_section_names_order_positions_and_unsettled(monkeypatch):
    from pathlib import Path
    from engine_core.email_board import _render_shadow_strategy_section
    from engine_core.strategy_engine.mailer import build_daily_summary_payload
    decisions = {'b1_dual_green': {'regime': {'target_exposure': 0, 'label': 'BEAR_CASH'}},
                 'unified_ab50_dtcool0': {'regime': {'target_exposure': 0, 'label': 'UNIFIED_IDLE'}}}
    marks = {'unified_ab50_dtcool0': {'positions': [{'symbol': '000001', 'qty': 100, 'cost_basis': 10}],
                                      'stock_names': {'000001': '测试股份'}}}
    payload = build_daily_summary_payload('2026-12-07', decisions, marks)
    result = payload['strategies']
    assert [item['name'] for item in result] == list(decisions)
    assert '测试股份' in result[1]['positions']
    assert next(x for x in result if x['name'] == 'b1_dual_green')['display_name'].startswith('牛熊双模快打')
    monkeypatch.setattr(Path, 'read_text', lambda self, **kwargs: json.dumps(payload))
    section = _render_shadow_strategy_section('2026-12-08')
    assert section.index('unified_ab50_dtcool0') < section.index('b1_dual_green')
    assert '牛熊双模快打(09:45买) [b1_dual_green]' in section
    assert '测试股份' in section
    assert 'NAV — (—)' in section and 'NAV 未知' not in section
