"""Registration contracts for the opt-in 09:45 expectation-gap strategy."""
from engine_core.strategy_engine.engine import all_strategy_specs


def test_egc45_is_opt_in_and_declares_execution_boundaries():
    specs = {s.name: s for s in all_strategy_specs()}
    spec = specs['egc45_expectation_gap']
    assert not spec.enabled
    assert spec.data_needs >= {'plate_members', 't4500', 'egc45', 't4545'}
    assert spec.buy_quotes_attr == 'quotes_094545'
    assert spec.sell_quotes_attr == 'quotes_094500'
    assert not spec.buy_before_sell

from dataclasses import replace
import pytest

from engine_core.strategy_engine.contracts import MarketSnapshot
from engine_core.strategy_engine.engine import (StrategyEngine, resolve_strategy_specs,
    strategy_run_mode, is_strategy_email_enabled)
from engine_core.strategy_engine.ledger import SingleAccountLedger
from engine_core.strategy_engine.mailer import (build_intraday_shadow_email,
    build_daily_summary_payload, build_eod_shadow_email, RECIPIENT)

NAME = 'egc45_expectation_gap'

def test_egc45_source_failure_degrades(monkeypatch):
    from engine_core.strategy_engine import adapters
    def fail(*args, **kwargs):
        raise RuntimeError('source unavailable')
    monkeypatch.setattr(adapters, '_load_hot_plate_frames', fail, raising=False)
    candidates, meta = adapters._build_egc45_inputs(None, '2026-11-27', {}, [], {}, {}, None)
    assert candidates == ()
    assert meta == {'status': 'DEGRADED:RuntimeError', 'detail': 'source unavailable'}

def test_egc45_chip_failure_degrades(monkeypatch):
    from engine_core.strategy_engine import adapters
    monkeypatch.setattr(adapters, '_load_hot_plate_frames', lambda *args: [])
    monkeypatch.setattr(adapters, '_select_hot_plate_frame', lambda *args: {})
    monkeypatch.setattr(adapters, '_ticks', lambda *args: {})
    class Reader:
        def read(self, dataset, start, end):
            assert dataset == 'chip'
            raise RuntimeError('chip unavailable')
    candidates, meta = adapters._build_egc45_inputs(Reader(), '2026-11-27', {}, ['2026-11-26'], {}, {}, None)
    assert candidates == ()
    assert meta == {'status': 'DEGRADED:RuntimeError', 'detail': 'chip unavailable'}


def test_t4545_missing_is_retryable_only_when_needed():
    from engine_core.strategy_engine.adapters import _ensure_live_0945_ready

    _ensure_live_0945_ready('2026-11-27', {}, None, set(), t4545=None)
    with pytest.raises(RuntimeError, match='intraday_0945_ticks_not_ready: 2026-11-27 t4545_count=0 t45_count=0'):
        _ensure_live_0945_ready('2026-11-27', {}, None, {'t4545'}, t4545=None)


def make_snapshot(count=1, *, day='2026-11-27', prior='2026-11-26', status='READY', div=2.0, alert=False):
    candidates = tuple({'symbol': f'300{i:03d}', 'name': f'股票{i}', 'amt_45_wan': 10000 - i,
                        'ref_px_45': 10, 'ret_45': 2, 'tick_open_ret_45': 1,
                        'vwap_dev_45': 0.2, 'intraday_pos_45': 0.6,
                        'theme': '题材', 'theme_chg_45': 1, 'mode_tag': 'S1+S2'} for i in range(count))
    buy = {c['symbol']: {'ap1': 11, 'av1': 100} for c in candidates}
    sell = {c['symbol']: {'bp1': 9, 'bv1': 100} for c in candidates}
    return MarketSnapshot(day, prior, day + 'T09:46:00', {'preopen_market_history': {'high_board_crowd_alert': alert}},
                          (), (), {}, quotes_094500=sell, quotes_094545=buy,
                          egc45_candidates=candidates, egc45_meta={'status': status, 'div45': div, 's1_count': count, 's2_count': count})


def spec():
    return next(s for s in all_strategy_specs() if s.name == NAME)


def test_default_whitelist_and_switch_matrix():
    assert {s.name for s in resolve_strategy_specs()} == {'b1_dual_green', 'c6_300_ice_pos20_top5', 'dt_s3_seat_follow'}
    for cfg, mode, email in [({}, 'off', False), ({NAME: {'enabled': True, 'email': False}}, 'on', False),
                              ({NAME: {'enabled': True, 'email': True}}, 'on', True),
                              ({NAME: {'mode': 'drain', 'email': True}}, 'drain', True),
                              ({NAME: False}, 'off', False)]:
        assert strategy_run_mode(NAME, cfg) == mode
        assert is_strategy_email_enabled(NAME, cfg, allow_drain=True) is email


@pytest.mark.parametrize(('count', 'weight'), [(1, 1/3), (2, 1/3), (3, 1/3), (5, 1/3)])
def test_position_caps(count, weight):
    result = StrategyEngine(spec(), SingleAccountLedger(cost_bps=0)).run_intraday(make_snapshot(count))
    count = min(count, 3)
    assert result['regime']['target_exposure'] == 1
    assert len(result['intents']) == count
    assert all(i['target_weight'] == pytest.approx(weight) for i in result['intents'])
    assert all(t['price'] == 11 for t in result['execution']['trades'])


def test_crowd_half_and_selector_does_not_consult_quotes():
    snap = make_snapshot(3, alert=True)
    result = StrategyEngine(spec(), SingleAccountLedger(cost_bps=0)).run_intraday(snap)
    assert (result['regime']['label'], result['regime']['target_exposure'], result['regime']['max_single_weight']) == ('EGC45_ON', .5, 1/6)
    assert all(i['target_weight'] == pytest.approx(1/6) for i in result['intents'])
    rows = (dict(snap.egc45_candidates[1], amt_45_wan=20000), *snap.egc45_candidates, snap.egc45_candidates[1])
    a = spec().selector.select(replace(snap, egc45_candidates=rows, quotes_094545={}))
    b = spec().selector.select(replace(snap, egc45_candidates=rows, quotes_094545={'unrelated': {}}))
    assert a == b and len(a.picks) == 3 and a.picks[0][0] == '300001'
    assert a.funnel_counts == {'s1_selected': 3, 's2_selected': 3, 'selected': 3}


@pytest.mark.parametrize(('status', 'div', 'count', 'reason'), [
    ('READY', 3.5, 1, 'DIV45_BRAKE'), ('READY', True, 1, 'DIV45_BRAKE'),
    ('READY', float('nan'), 1, 'DIV45_BRAKE'), ('READY', None, 1, 'DIV45_BRAKE'),
    ('MISSING', 2, 1, 'MISSING'), ('READY', 2, 0, 'NO_EGC45_SIGNAL')])
def test_off_still_sells_overnight(status, div, count, reason):
    ledger = SingleAccountLedger(cost_bps=0)
    engine = StrategyEngine(spec(), ledger)
    engine.run_intraday(make_snapshot())
    snap = make_snapshot(count, day='2026-11-30', prior='2026-11-27', status=status, div=div)
    snap = replace(snap, quotes_094500={'300000': {'bp1': 9, 'bv1': 100}})
    result = engine.run_intraday(snap)
    assert result['regime']['label'] == 'EGC45_OFF' and result['regime']['reasons'] == (reason,)
    assert [(t['side'], t['price']) for t in result['execution']['trades']] == [('SELL', 9)]
    assert not ledger.positions


def test_on_drain_t1_and_email_rendering():
    ledger = SingleAccountLedger(cost_bps=0)
    engine = StrategyEngine(spec(), ledger)
    first = engine.run_intraday(make_snapshot())
    second = engine.run_intraday(make_snapshot(day='2026-11-30', prior='2026-11-27'))
    assert [(t['side'], t['price']) for t in second['execution']['trades']] == [('SELL', 9), ('BUY', 11)]
    drain = engine.run_intraday(make_snapshot(day='2026-12-01', prior='2026-11-30'), drain_only=True)
    assert [t['side'] for t in drain['execution']['trades']] == ['SELL']
    assert not ledger.positions and drain['regime']['label'] == 'DRAIN_EXIT'
    third = engine.run_intraday(make_snapshot(day='2026-12-02', prior='2026-12-01'), drain_only=True)
    assert third['execution']['trades'] == []
    for enabled in (False, True):
        assert is_strategy_email_enabled(NAME, {NAME: {'enabled': True, 'email': enabled}}) is enabled
    dt_spec = next(s for s in all_strategy_specs() if s.name == 'dt_s3_seat_follow')
    dt = StrategyEngine(dt_spec, SingleAccountLedger(cost_bps=0)).run_intraday(make_snapshot())
    for records in ({NAME: first}, {NAME: first, 'dt_s3_seat_follow': dt}, {'dt_s3_seat_follow': dt, NAME: first}):
        mail = build_intraday_shadow_email('2026-11-27', records, recipients=[RECIPIENT])
        for part in ('plain', 'html'):
            text = mail.get_body(preferencelist=(part,)).get_content()
            assert all(word not in text for word in ('未知', '板块未知', '<table', '<pre>'))
        assert '09:45额' in mail.get_body(preferencelist=('html',)).get_content()
    no_theme = dict(first, selection={**first['selection'], 'themes': ()})
    payload = build_daily_summary_payload('2026-11-27', {NAME: no_theme}, {NAME: {'nav': 1.0}})
    assert '预期差双模(S1+S2) → 预期差候选' in payload['strategies'][0]['derivation']
    mark = ledger.mark_eod('2026-12-02', {})
    mail = build_eod_shadow_email('2026-11-27', {NAME: mark}, recipients=[RECIPIENT], intraday_decisions={NAME: first})
    for part in ('plain', 'html'):
        text = mail.get_body(preferencelist=(part,)).get_content()
        assert all(word not in text for word in ('未知', '板块未知', '<table', '<pre>'))


def test_selector_limit_order_and_half_summary():
    snap = make_snapshot(8, alert=True)
    rows = list(snap.egc45_candidates)
    rows[0] = dict(rows[0], amt_45_wan=9999)
    rows[1] = dict(rows[1], amt_45_wan=9999)
    rows.append(dict(rows[0], amt_45_wan=1))
    selected = spec().selector.select(replace(snap, egc45_candidates=rows))
    assert [p[0] for p in selected.picks] == ['300000', '300001', '300002']
    result = StrategyEngine(spec(), SingleAccountLedger(cost_bps=0)).run_intraday(replace(snap, egc45_candidates=rows))
    result['selection']['themes'] = ()
    payload = build_daily_summary_payload(snap.trade_date, {NAME: result})
    assert '预期差双模(减半) → 预期差候选' in payload['strategies'][0]['derivation']

@pytest.mark.live
def test_real_ipo_filter_and_divergence_brake(monkeypatch):
    import sys
    from engine_core.strategy_engine import adapters

    original = adapters._compute_egc45_inputs
    observed = {}
    def observe(*args):
        def trace(frame, event, arg):
            if frame.f_code is original.__code__ and event == 'return':
                observed[args[1]] = {key: frame.f_locals[key] for key in ('market', 'links', 'features')}
                observed[args[1]]['counts'] = {s: sum(s in args[2][d] for d in args[3])
                                                for s in ('301661', '688845', '001381')}
            return trace
        sys.settrace(trace)
        try:
            return original(*args)
        finally:
            sys.settrace(None)
    monkeypatch.setattr(adapters, '_compute_egc45_inputs', observe)
    snapshots = {day: adapters.load_live_shadow_snapshot(day, '/home/exedev/validation/operator-runs/taos-cfg',
        shadow_dir='/home/exedev/core-data/shadow_strategies', extra_needs=('plate_members', 't4500', 'egc45', 't4545'))
        for day in ('2026-12-08', '2026-12-04', '2026-11-03', '2026-11-12')}
    for day, symbols in [('2026-12-08', ('301661', '688845')), ('2026-11-03', ('001381',))]:
        for symbol in symbols:
            assert observed[day]['counts'][symbol] < 5
            assert symbol not in {row[0] for row in observed[day]['market']}
            assert symbol not in observed[day]['links']
            assert symbol not in observed[day]['features']
            assert symbol not in {row['symbol'] for row in snapshots[day].egc45_candidates}
    dec = snapshots['2026-12-08']
    evo = next(s for s in all_strategy_specs() if s.name == 'egc45_evo_gated')
    assert dec.egc45_meta['hp_45_top5_net_yi'] < 25.0
    assert 'yhot_top3_45' in dec.egc45_meta
    assert evo.regime.detect(dec).reasons == ('EVO_WEAK_FLOW_BRAKE',)
    assert spec().regime.detect(dec).label == 'EGC45_ON'
    assert snapshots['2026-12-08'].egc45_meta['div45'] == pytest.approx(-1.866312, abs=1e-5)
    assert [p[0] for p in spec().selector.select(snapshots['2026-12-08']).picks] == ['600127', '002565', '603667']
    for day in ('2026-12-04', '2026-11-12'):
        assert snapshots[day].egc45_meta['div45'] >= 3.5
        decision = spec().regime.detect(snapshots[day])
        assert decision.label == 'EGC45_OFF' and decision.target_exposure == 0
        assert 'DIV45_BRAKE' in decision.reasons


@pytest.mark.live
def test_hot_plate_required_slots_do_not_query_td(monkeypatch):
    import taos
    from engine_core.strategy_engine import adapters
    from engine_core.sentiment_review.adapters.td_reader import TDReader

    def unexpected(*args, **kwargs):
        pytest.fail('covered Redis slots must not query TD')
    monkeypatch.setattr(taos, 'connect', unexpected)
    reader = TDReader(config='/home/exedev/validation/operator-runs/taos-cfg')
    frames = adapters._load_hot_plate_frames(reader, '2026-12-07', ('t28', 't45'))
    assert adapters._select_hot_plate_frame(frames, '2026-12-07', 't28')
    assert adapters._select_hot_plate_frame(frames, '2026-12-07', 't45')

@pytest.mark.live
def test_real_star_contributes_capacity_but_is_not_a_candidate(monkeypatch):
    import sys
    from engine_core.strategy_engine import adapters

    original = adapters._compute_egc45_inputs
    capacities = []
    def observe(*args):
        def run(call_args):
            def trace(frame, event, arg):
                if frame.f_code is original.__code__ and event == 'return':
                    capacities.append(dict(frame.f_locals['capacity']))
                return trace
            sys.settrace(trace)
            try:
                return original(*call_args)
            finally:
                sys.settrace(None)
        result = run(args)
        members = dict(args[4], rows=[r for r in args[4]['rows'] if not str(r.get('symbol', '')).startswith('688')])
        run((*args[:4], members, *args[5:]))
        return result
    monkeypatch.setattr(adapters, '_compute_egc45_inputs', observe)
    snap = adapters.load_live_shadow_snapshot('2026-11-27', '/home/exedev/validation/operator-runs/taos-cfg',
        shadow_dir='/home/exedev/core-data/shadow_strategies', extra_needs=('plate_members', 't4500', 'egc45', 't4545'))
    assert snap.egc45_meta['status'] == 'READY'
    assert snap.egc45_meta['hp_45_top5_net_yi'] >= 25.0
    assert snap.egc45_meta['yhot_top3_45'] == pytest.approx(-0.3, abs=0.2)
    evo = next(s for s in all_strategy_specs() if s.name == 'egc45_evo_gated')
    assert evo.regime.detect(snap).label == 'EGC45_ON'
    assert spec().regime.detect(snap).label == 'EGC45_ON'
    assert any(values[0] > capacities[1].get(code, [0, 0])[0] or values[1] > capacities[1].get(code, [0, 0])[1] + 1e-8
               for code, values in capacities[0].items())
    assert snap.egc45_candidates
    assert all(c['symbol'].startswith(('00', '60', '30')) for c in snap.egc45_candidates)
    tfd = next(s for s in all_strategy_specs() if s.name == 'tfd45_trend_dip')
    assert snap.tfd45_candidates
    assert tfd.regime.detect(snap).label == 'TFD45_ON'
    selection = tfd.selector.select(snap)
    assert [p[0] for p in selection.picks] == [c['symbol'] for c in snap.tfd45_candidates[:2]]
    assert tfd.regime.detect(replace(snap, egc45_meta={**snap.egc45_meta, 'div45': 3.5})).label == 'TFD45_OFF'


@pytest.mark.live
def test_disabled_egc45_does_not_load_plates_or_chip(monkeypatch):
    from engine_core.strategy_engine import adapters, engine
    from engine_core.sentiment_review.adapters.td_reader import TDReader

    monkeypatch.setattr(engine, 'resolve_strategy_specs', lambda _: ())
    monkeypatch.setattr(engine, 'resolve_drain_strategy_specs', lambda *args: ())
    def unexpected(*args, **kwargs):
        pytest.fail('disabled egc45 must not load hot plates')
    monkeypatch.setattr(adapters, '_load_hot_plate_frames', unexpected)
    read = TDReader.read
    def checked_read(self, dataset, *args, **kwargs):
        assert dataset != 'chip'
        return read(self, dataset, *args, **kwargs)
    monkeypatch.setattr(TDReader, 'read', checked_read)
    snap = adapters.load_live_shadow_snapshot('2026-12-07', '/home/exedev/validation/operator-runs/taos-cfg')
    assert snap.source_metadata['egc45_status'] == 'DISABLED'


def test_evo_registration_and_flow_brakes():
    evo = {s.name: s for s in all_strategy_specs()}['egc45_evo_gated']
    assert not evo.enabled
    assert evo.data_needs >= {'plate_members', 't4500', 'egc45', 't4545'}
    assert {s.name for s in resolve_strategy_specs()} == {'b1_dual_green', 'c6_300_ice_pos20_top5', 'dt_s3_seat_follow'}
    for flow, hot, reason in [(19.9, 0, 'EVO_WEAK_FLOW_BRAKE'), (None, 0, 'EVO_WEAK_FLOW_BRAKE'), (30, 6.2, 'EVO_OLD_HOT_CLIMAX_BRAKE')]:
        snap = make_snapshot()
        snap = replace(snap, egc45_meta={**snap.egc45_meta, 'hp_45_top5_net_yi': flow, 'yhot_top3_45': hot})
        assert evo.regime.detect(snap).reasons == (reason,)
        assert evo.regime.detect(snap).label == 'EGC45_OFF'
        assert spec().regime.detect(snap).label == 'EGC45_ON'


def test_evo_brake_sells_overnight_and_email():
    evo = next(s for s in all_strategy_specs() if s.name == 'egc45_evo_gated')
    ledger = SingleAccountLedger(cost_bps=0)
    engine = StrategyEngine(evo, ledger)
    snap = make_snapshot()
    snap = replace(snap, egc45_meta={**snap.egc45_meta, 'hp_45_top5_net_yi': 30, 'yhot_top3_45': 1})
    first = engine.run_intraday(snap)
    assert first['regime']['label'] == 'EGC45_ON'
    next_day = make_snapshot(day='2026-11-30', prior='2026-11-27')
    next_day = replace(next_day, egc45_meta={**next_day.egc45_meta, 'hp_45_top5_net_yi': 19.9})
    result = engine.run_intraday(next_day)
    assert result['regime']['reasons'] == ('EVO_WEAK_FLOW_BRAKE',)
    assert [(t['side'], t['price']) for t in result['execution']['trades']] == [('SELL', 9)]
    assert not ledger.positions
    mail = build_intraday_shadow_email('2026-11-27', {evo.name: first}, recipients=[RECIPIENT])
    for part in ('plain', 'html'):
        text = mail.get_body(preferencelist=(part,)).get_content()
        assert all(word not in text for word in ('未知', '<table', '<pre>'))


def test_tfd45_registration_and_router_caps_are_configurable():
    from engine_core.strategy_engine.engine import resolve_router_configs
    from engine_core.strategy_engine.unified_portfolio import ROUTER_V2_0_NAME

    strategy = {s.name: s for s in all_strategy_specs()}['tfd45_trend_dip']
    assert not strategy.enabled
    assert strategy.data_needs >= {'plate_members', 't4500', 'egc45', 't4545'}
    params = {'tfd_cap': .2, 'tfd_single_cap': .15, 'intraday_cap': .7, 'total_cap': .9}
    _, config, pillars = resolve_router_configs({ROUTER_V2_0_NAME: {'params': params}})[ROUTER_V2_0_NAME]
    assert 'tfd45_trend_dip' in pillars
    assert all(getattr(config, key) == value for key, value in params.items())
