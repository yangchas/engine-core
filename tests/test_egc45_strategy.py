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


@pytest.mark.parametrize(('count', 'weight'), [(1, 1/3), (2, 1/3), (3, 1/3), (5, 1/5)])
def test_position_caps(count, weight):
    result = StrategyEngine(spec(), SingleAccountLedger(cost_bps=0)).run_intraday(make_snapshot(count))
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
    assert [p[0] for p in selected.picks] == ['300000', '300001', '300002', '300003', '300004', '300005']
    result = StrategyEngine(spec(), SingleAccountLedger(cost_bps=0)).run_intraday(replace(snap, egc45_candidates=rows))
    result['selection']['themes'] = ()
    payload = build_daily_summary_payload(snap.trade_date, {NAME: result})
    assert '预期差双模(减半) → 预期差候选' in payload['strategies'][0]['derivation']
