from engine_core.strategy_engine.engine import resolve_router_configs


def test_strategy_exposure_override(tmp_path):
    from engine_core.strategy_engine.engine import resolve_strategy_specs, resolve_drain_strategy_specs, StrategyEngine
    name = 'baseline_low_pos20'
    path = tmp_path / 'strategies.json'
    path.write_text(json.dumps({name: {'enabled': True, 'max_exposure': 0.25}}))
    spec = next(s for s in resolve_strategy_specs(path) if s.name == name)
    quotes = recorded_quotes()
    snap = MarketSnapshot('2026-11-16', '2026-11-13', '2026-11-16T09:45:45', {}, [], [], quotes)
    result = StrategyEngine(spec, SingleAccountLedger()).run_intraday(snap)
    assert result['regime']['target_exposure'] == 0.25
    path.write_text(json.dumps({name: {'mode': 'drain', 'params': {'max_exposure': 0.2}}}))
    (tmp_path / (name + '.json')).write_text(json.dumps({'ledger': {'positions': [{}]}}))
    assert resolve_drain_strategy_specs(path, tmp_path)[0].max_exposure == 0.2
    for value in (-0.1, 1.1, float('nan'), True, '0.5'):
        path.write_text(json.dumps({name: {'enabled': True, 'max_exposure': value}}))
        with pytest.raises(ValueError):
            resolve_strategy_specs(path)


def test_strategy_ctl_configuration_and_open_position_guard(tmp_path, capsys):
    from engine_core.strategy_engine import cli
    name = 'b1_dual_green'
    path = tmp_path / 'strategies.json'
    path.write_text(json.dumps({name: {'enabled': True}, 'router_v2_0_sharp': {'pillars': []}}))
    (tmp_path / (name + '.json')).write_text(json.dumps({'ledger': {'positions': [{}]}}))
    base = ['strategy-ctl', '--shadow-dir', str(tmp_path), '--strategy', name]
    with pytest.raises(SystemExit):
        cli.main(base + ['--mode', 'off'])
    assert json.loads(path.read_text())[name]['enabled'] is True
    assert cli.main(base + ['--mode', 'drain', '--email', 'off', '--router-pillar', 'add', '--max-exposure', '0.4', '--param', 'cost_bps=40']) == 0
    cfg = json.loads(path.read_text())
    assert cfg[name]['mode'] == 'drain' and cfg[name]['email'] is False
    assert cfg[name]['max_exposure'] == 0.4 and cfg[name]['params']['cost_bps'] == 40
    assert name in cfg['router_v2_0_sharp']['pillars']
    assert cli.main(base + ['--mode', 'off', '--force', '--router-pillar', 'remove', '--max-exposure', 'none']) == 0
    cfg = json.loads(path.read_text())
    assert cfg[name]['mode'] == 'off' and cfg[name]['max_exposure'] is None
    assert name not in cfg['router_v2_0_sharp']['pillars']
    assert cli.main(['strategy-ctl', '--shadow-dir', str(tmp_path), '--show']) == 0
    assert name in capsys.readouterr().out


def test_router_defaults_disabled():
    configs = resolve_router_configs({}, None)
    assert configs['router_v1_0_toolbox'][0] is False
    assert configs['router_v1_0_toolbox'][1].use_inertia is False
    assert configs['router_v1_1_inertia'][0] is False
    assert configs['router_v1_1_inertia'][1].use_inertia is True

import json
from dataclasses import replace
from pathlib import Path

import pytest

from engine_core.strategy_engine.contracts import MarketSnapshot
from engine_core.strategy_engine.ledger import SingleAccountLedger
from engine_core.strategy_engine.unified_portfolio import (
    B1, C6, DT, EGC45, EGC45_EVO, ROUTER_V1_1_NAME,
    RouterPortfolioConfig, run_router_intraday,
)


def recorded_quotes():
    root = Path(__file__).parent / 'fixtures/real'
    quotes = {}
    for path in sorted(root.glob('td_stock_tick_2026-11-16_*_092430_092600_*.json')):
        raw = json.loads(path.read_text())
        rows = (dict(zip(raw['columns'], row)) for row in reversed(raw['rows']))
        tick = next((r for r in rows if r.get('ap1_milli') and r.get('av1') and r.get('bp1_milli') and r.get('bv1')), None)
        if tick:
            quotes[tick['symbol']] = tick
    assert len(quotes) >= 10
    return quotes


def signal(symbols, metrics=None):
    return {'regime': {'target_exposure': 1, 'metrics': metrics or {}}, 'selection': {'picks': symbols}}


def run(decisions, *, latest=None, state=None, config=RouterPortfolioConfig(), ledger=None, snapshot=None, drain=False):
    quotes = recorded_quotes()
    snap = snapshot or MarketSnapshot('2026-11-16', '2026-11-13', '2026-11-16T09:45:45', {}, [], [], quotes, quotes_093005=quotes, quotes_094500=quotes, quotes_094545=quotes)
    ledger = ledger or SingleAccountLedger(initial_cash=100000, cost_bps=0)
    row = {'trade_date': snap.trade_date, 'hp_45_top5_net_yi': 30, 'clean_div45': 2, 'yhot_top3_45': 2}
    row.update(latest or {})
    decision, state = run_router_intraday(snap, decisions, ledger, state or {}, config, evolution_summary={'latest': row}, drain_only=drain)
    return decision, state, ledger


def amounts(decision, origin):
    return [x['amount_yuan'] for x in decision['selection']['evidence'] if x['origin'] == origin]


def test_v2_overnight_hold_exit_budget_and_drain():
    from engine_core.strategy_engine.unified_portfolio import (LKL_A, LKL_B, CYB_1B, TLD,
        RouterV2PortfolioConfig, run_router_v2_intraday)
    q = recorded_quotes()
    s = list(q)
    snap = MarketSnapshot('2026-11-16', '2026-11-13', '2026-11-16T09:45:45', {}, [], [], q,
        quotes_0925_lkl=q, quotes_0925_cyb=q, quotes_0925_tld=q, quotes_093005=q, quotes_094500=q, quotes_094545=q)
    ledger = SingleAccountLedger(initial_cash=100000, cost_bps=0)
    cfg = RouterV2PortfolioConfig()
    d, state = run_router_v2_intraday(snap, {LKL_A: signal(s[:1]), LKL_B: signal(s[1:2]), CYB_1B: signal(s[2:4]), TLD: signal(s[4:5])}, ledger, {}, cfg)
    assert sum(x['amount_yuan'] for x in d['selection']['evidence']) <= 65000 + 1e-6
    assert any(p.symbol == s[0] for p in ledger.positions)
    next_snap = replace(snap, trade_date='2026-11-17', prior_trade_date='2026-11-16', asof_ts='2026-11-17T09:45:45', lkl_meta={'held_prev_close_lu': {s[0]: True}})
    d, state = run_router_v2_intraday(next_snap, {}, ledger, state, cfg)
    assert any(p.symbol == s[0] for p in ledger.positions)
    assert not any(t['symbol'] == s[0] for t in d['execution']['trades'])
    third = replace(next_snap, trade_date='2026-11-18', prior_trade_date='2026-11-17', asof_ts='2026-11-18T09:45:45', lkl_meta={'held_prev_close_lu': {s[0]: False}})
    d, state = run_router_v2_intraday(third, {EGC45_EVO: signal(s[5:6])}, ledger, state, cfg)
    assert [t['side'] for t in d['execution']['trades']] == ['SELL', 'BUY']
    fourth = replace(third, trade_date='2026-11-19', prior_trade_date='2026-11-18', asof_ts='2026-11-19T09:45:45')
    d, _ = run_router_v2_intraday(fourth, {LKL_A: signal(s[:1]), EGC45_EVO: signal(s[6:7])}, ledger, state, cfg, drain_only=True)
    assert all(t['side'] == 'SELL' for t in d['execution']['trades'])


def test_v2_overnight_limit_up_position_renders_hold_mail():
    from engine_core.strategy_engine.mailer import RECIPIENT, build_intraday_shadow_email
    from engine_core.strategy_engine.unified_portfolio import ROUTER_V2_0_NAME, LKL_A, RouterV2PortfolioConfig, run_router_v2_intraday
    q = recorded_quotes()
    symbol = next(iter(q))
    snap = MarketSnapshot('2026-11-16', '2026-11-13', '2026-11-16T09:45:45', {}, [], [], q, quotes_0925_lkl=q)
    ledger = SingleAccountLedger(initial_cash=100000, cost_bps=0)
    _, state = run_router_v2_intraday(snap, {LKL_A: signal([symbol])}, ledger, {})
    snap = replace(snap, trade_date='2026-11-17', prior_trade_date='2026-11-16', asof_ts='2026-11-17T09:45:45', lkl_meta={'held_prev_close_lu': {symbol: True}})
    decision, _ = run_router_v2_intraday(snap, {}, ledger, state, RouterV2PortfolioConfig())
    position = next(p for p in decision['positions'] if p['symbol'] == symbol)
    assert position['origin'] == LKL_A and position['held_prev_close_lu'] is True
    assert 'origin' not in ledger.to_dict()['positions'][0]
    html = build_intraday_shadow_email(snap.trade_date, {ROUTER_V2_0_NAME: decision}, recipients=[RECIPIENT]).get_body(preferencelist=('html',)).get_content()
    assert '格局持有 · 昨日封板不卖' in html


def test_v2_chinese_mail():
    from engine_core.strategy_engine.mailer import RECIPIENT, build_intraday_shadow_email, build_eod_shadow_email
    from engine_core.strategy_engine.unified_portfolio import ROUTER_V2_0_NAME, LKL_A, RouterV2PortfolioConfig, run_router_v2_intraday
    q = recorded_quotes()
    snap = MarketSnapshot('2026-11-16', '2026-11-13', '2026-11-16T09:45:45', {}, [], [], q, quotes_0925_lkl=q)
    ledger = SingleAccountLedger(initial_cash=100000, cost_bps=0)
    d, _ = run_router_v2_intraday(snap, {LKL_A: signal(list(q)[:1])}, ledger, {}, RouterV2PortfolioConfig())
    mark = ledger.mark_eod(snap.trade_date, {})
    mark.update(strategy=ROUTER_V2_0_NAME, positions=ledger.to_dict()['positions'], stock_names={})
    records = {ROUTER_V2_0_NAME: d}
    messages = (build_intraday_shadow_email(snap.trade_date, records, recipients=[RECIPIENT]),
                build_eod_shadow_email(snap.trade_date, {ROUTER_V2_0_NAME: mark}, recipients=[RECIPIENT], intraday_decisions=records))
    for message in messages:
        content = str(message['Subject']) + ''.join(part.get_content() for part in message.iter_parts())
        assert '未知' not in content and ROUTER_V2_0_NAME not in content
        assert '锋利' in content


def test_sharp_mail_action_priority_and_exposure():
    from engine_core.strategy_engine.mailer import RECIPIENT, build_intraday_shadow_email, build_eod_shadow_email
    from engine_core.strategy_engine.unified_portfolio import ROUTER_V2_0_NAME, LKL_A, RouterV2PortfolioConfig, run_router_v2_intraday
    q = recorded_quotes()
    snap = MarketSnapshot('2026-12-11', '2026-12-10', '2026-12-11T09:45:45', {}, [], [], q, quotes_0925_lkl=q)
    ledger = SingleAccountLedger(initial_cash=100000, cost_bps=0)
    decision, _ = run_router_v2_intraday(snap, {}, ledger, {}, RouterV2PortfolioConfig())
    decision['stock_names'] = {'002268': '电科网安', '002642': '荣联科技', '600001': '持有股'}
    decision['execution']['trades'] = [
        {'side': 'SELL', 'symbol': '002642', 'qty': 1000, 'price': 10, 'fee': 0, 'batch_id': 'sold'},
        {'side': 'BUY', 'symbol': '002268', 'qty': 5000, 'price': 10, 'fee': 0, 'batch_id': 'new'},
    ]
    decision['selection']['evidence'] = [{'symbol': '002268', 'batch_id': 'new', 'origin': LKL_A, 'origin_short': '换代真龙', 'weight_pct': 50.0, 'amount_yuan': 50000}]
    decision['positions'] = [{'symbol': '600001', 'qty': 100, 'cost_basis': 10, 'buy_date': '2026-12-10', 'batch_id': 'held', 'origin': LKL_A, 'held_prev_close_lu': True}]
    mark = {'strategy': ROUTER_V2_0_NAME, 'nav': 1.0, 'cash': 50000, 'equity': 100000, 'max_drawdown': 0, 'positions': decision['positions'], 'stock_names': decision['stock_names']}
    other = {**decision, 'strategy': 'unified_ab50_dtcool0', 'execution': {**decision['execution'], 'trades': []}, 'positions': []}
    other_mark = {**mark, 'strategy': 'unified_ab50_dtcool0', 'positions': []}
    intraday = build_intraday_shadow_email(snap.trade_date, {ROUTER_V2_0_NAME: decision}, recipients=[RECIPIENT])
    eod = build_eod_shadow_email(snap.trade_date, {'unified_ab50_dtcool0': other_mark, ROUTER_V2_0_NAME: mark}, recipients=[RECIPIENT], intraday_decisions={'unified_ab50_dtcool0': other, ROUTER_V2_0_NAME: decision})
    html = intraday.get_body(preferencelist=('html',)).get_content()
    eod_html = eod.get_body(preferencelist=('html',)).get_content()
    assert '锋利路由净值' in str(eod['Subject'])
    assert '锋利路由实盘指令' in html and '精锐锋利总控路由' in html
    assert all(x in html for x in ('卖出 · 落袋', '买入 · 仓位 50.0%', '格局持有 · 昨日封板不卖', '002268 电科网安', '002642 荣联科技'))
    assert '仓位 50.0%' in eod_html
    for content in (html, eod_html):
        assert all(x not in content for x in ('<table', '<pre', 'BUY ', 'SELL ', 'router_v2_0_sharp'))


def test_egc_priority_and_b1_limits():
    s = list(recorded_quotes())
    d, _, ledger = run({EGC45: signal(s[:2]), B1: signal(s[2:7])})
    assert sum(amounts(d, EGC45)) == pytest.approx(2 * 100000 / 3)
    assert sum(amounts(d, B1)) == pytest.approx(30000)
    assert [x['origin'] for x in d['selection']['evidence']][:2] == [EGC45, EGC45]
    assert ledger.cash >= 0
    solo, _, _ = run({B1: signal(s[:6])})
    assert sum(amounts(solo, B1)) == pytest.approx(50000)
    assert max(amounts(solo, B1)) <= 10000


@pytest.mark.parametrize('latest', [{'hp_45_top5_net_yi': 16.8}, {'clean_div45': 3.8}])
def test_gate_cash(latest):
    s = list(recorded_quotes())
    d, _, ledger = run({EGC45: signal(s[:3]), B1: signal(s[3:])}, latest=latest)
    assert d['regime']['label'] == 'ROUTER_CASH_GATE'
    assert ledger.cash == 100000


def test_retreat_morning_and_late_caps():
    s = list(recorded_quotes())
    cfg = RouterPortfolioConfig(portfolio_name=ROUTER_V1_1_NAME, use_inertia=True)
    d, _, ledger = run({C6: signal(s[:1]), DT: signal(s[1:2]), EGC45: signal(s[2:5]), B1: signal(s[5:])}, latest={'regime_inertia_prev': 'RETREAT_INERTIA'}, config=cfg)
    assert sum(amounts(d, C6)) == pytest.approx(20000)
    assert sum(amounts(d, DT)) == pytest.approx(12500)
    assert sum(amounts(d, EGC45)) == pytest.approx(40000)
    assert max(amounts(d, EGC45)) <= 20000
    assert not amounts(d, B1)
    assert ledger.cash >= 0


def test_t1_drain_and_lockup():
    quotes = recorded_quotes()
    s = list(quotes)
    cfg = RouterPortfolioConfig()
    _, state, ledger = run({EGC45: signal(s[:1])}, config=cfg)
    next_snap = MarketSnapshot('2026-11-17', '2026-11-16', '2026-11-17T09:45:45', {}, [], [], quotes, quotes_093005=quotes, quotes_094500=quotes, quotes_094545=quotes)
    d, _, ledger = run({EGC45: signal(s[1:2])}, ledger=ledger, state=state, snapshot=next_snap)
    assert [t['side'] for t in d['execution']['trades']] == ['SELL', 'BUY']
    assert ledger.cash >= 0
    locked = dict(quotes)
    locked[s[1]] = {**quotes[s[1]], 'bv1': 0}
    next_snap = replace(next_snap, trade_date='2026-11-18', prior_trade_date='2026-11-17', asof_ts='2026-11-18T09:45:45', quotes_094500=locked, quotes_0945=locked)
    d, _, _ = run({EGC45: signal(s[2:3])}, ledger=ledger, state={'position_pillars': {ledger.positions[0].batch_id: EGC45}}, snapshot=next_snap, drain=True)
    assert d['regime']['label'] == 'ROUTER_DRAIN'
    assert d['execution']['sell_lockups'] == 1
    assert not d['execution']['trades']


def test_morning_counterfactual_and_fallback():
    s = list(recorded_quotes())
    decisions = {C6: signal(s[:1]), DT: signal(s[1:2]), EGC45: signal(s[2:3], {'hp_45_top5_net_yi': 30, 'div45': 2})}
    good, _, _ = run(decisions)
    bad, _, _ = run(decisions, latest={'hp_45_top5_net_yi': 16.8, 'clean_div45': 3.8, 'yhot_top3_45': 9})
    def early(d):
        return [(x['symbol'], x['amount_yuan']) for x in d['selection']['evidence'] if x['origin'] in (C6, DT)]
    assert early(good) == early(bad)
    fallback, _, _ = run(decisions, latest={'trade_date': '2026-11-13'}, state={'last_inertia': 'RETREAT_INERTIA'})
    assert fallback['regime']['metrics']['gate45'] is True
    assert fallback['regime']['metrics']['prev_inertia'] == 'RETREAT_INERTIA'


def test_custom_config_and_evo_fallback():
    cfg = {'router_v1_1_inertia': {'enabled': True, 'pillars': [EGC45_EVO, B1], 'params': {'egc_cap': 0.4, 'use_inertia': False}}}
    enabled, config, active = resolve_router_configs(cfg, {EGC45_EVO, B1})['router_v1_1_inertia']
    assert enabled and active == (EGC45_EVO, B1)
    assert config.egc_cap == 0.4 and config.use_inertia is False
    s = list(recorded_quotes())
    d, _, _ = run({EGC45_EVO: signal(s[:3])}, config=config)
    assert sum(amounts(d, EGC45_EVO)) == pytest.approx(40000)


def test_router_runtime_and_chinese_labels(tmp_path):
    from engine_core.strategy_engine import cli, mailer
    from engine_core.strategy_engine.unified_portfolio import ROUTER_V1_0_NAME
    (tmp_path / 'strategies.json').write_text(json.dumps({ROUTER_V1_0_NAME: {'enabled': True}, B1: {'enabled': True}}))
    assert ROUTER_V1_0_NAME in cli._shadow_names(tmp_path)
    assert mailer._ROUTER_LABEL_ZH['ROUTER_CASH_GATE'] == '弱流抽血空仓'


@pytest.mark.parametrize('mode', ['on', 'drain', 'off'])
@pytest.mark.parametrize('email', [True, False])
def test_router_switch_matrix(tmp_path, mode, email):
    from engine_core.strategy_engine import cli
    from engine_core.strategy_engine.unified_portfolio import ROUTER_PORTFOLIO_NAMES
    cfg = {B1: {'enabled': True}, 'lkl_space_dragon': {'enabled': True}}
    for name in ROUTER_PORTFOLIO_NAMES:
        cfg[name] = {'enabled': mode == 'on', 'mode': mode, 'email': email}
        if mode == 'drain':
            (tmp_path / (name + '.json')).write_text(json.dumps({'last_trade_date': '2026-11-16', 'ledger': {'positions': [{}]}}))
    (tmp_path / 'strategies.json').write_text(json.dumps(cfg))
    for name in ROUTER_PORTFOLIO_NAMES:
        assert (name in cli._shadow_names(tmp_path)) == (mode != 'off')
        assert (name in cli._email_shadow_names(tmp_path)) == (mode != 'off' and email)


def test_router_chinese_mail_and_summary_from_recorded_ticks():
    from engine_core.strategy_engine.mailer import (RECIPIENT, build_intraday_shadow_email,
        build_eod_shadow_email, render_daily_summary_md)
    from engine_core.strategy_engine.unified_portfolio import ROUTER_V1_0_NAME
    symbols = list(recorded_quotes())
    active, _, ledger = run({EGC45: signal(symbols[:1])}, config=RouterPortfolioConfig(portfolio_name=ROUTER_V1_1_NAME, use_inertia=True), latest={'regime_inertia_prev': 'RETREAT_INERTIA'})
    cash, _, empty_ledger = run({}, latest={'hp_45_top5_net_yi': 16.8})
    records = {ROUTER_V1_1_NAME: active, ROUTER_V1_0_NAME: cash}
    prices = {p.symbol: p.cost_basis for p in ledger.positions}
    marks = {}
    for name, account in ((ROUTER_V1_1_NAME, ledger), (ROUTER_V1_0_NAME, empty_ledger)):
        mark = account.mark_eod('2026-11-16', prices)
        mark.update(strategy=name, positions=account.to_dict()['positions'], stock_names={})
        marks[name] = mark
    messages = [build_intraday_shadow_email('2026-11-16', records, recipients=[RECIPIENT]),
                build_eod_shadow_email('2026-11-16', marks, recipients=[RECIPIENT], intraday_decisions=records)]
    subject = str(build_intraday_shadow_email('2026-12-09', records, recipients=[RECIPIENT],
        evolution_summary={'latest': {'router_quadrant': 'QUAD_D_CASH'}})['Subject'])
    assert subject == '【09:45 早盘策略】弱流抽血空仓 · 路由1只'
    assert len(subject) < 50 and all(token not in subject for token in ('12-09', 'BEAR', 'BULL', 'NAV='))
    contents = [part.get_content() for msg in messages for part in msg.iter_parts()]
    contents.append(render_daily_summary_md('2026-11-16', records, marks))
    for content in contents:
        assert '<table' not in content and '未知' not in content
        for raw in ('ROUTER_', 'QUAD_', 'RETREAT_INERTIA', 'router_v1_', 'BUY ', 'SELL '):
            assert raw not in content
        assert '弱流抽血空仓' in content and '防守退潮' in content


def test_v2_configured_intraday_and_total_caps_and_drain():
    from engine_core.strategy_engine.unified_portfolio import TFD45, RouterV2PortfolioConfig, run_router_v2_intraday
    quotes = recorded_quotes()
    symbols = list(quotes)
    snap = MarketSnapshot('2026-11-16', '2026-11-13', '2026-11-16T09:45:45', {}, [], [], quotes, quotes_094500=quotes, quotes_094545=quotes)
    ledger = SingleAccountLedger(initial_cash=100000, cost_bps=0)
    cfg = RouterV2PortfolioConfig(egc_cap=.4, egc_single_cap=.4, tfd_cap=.2, tfd_single_cap=.15, intraday_cap=.5, total_cap=.5)
    decision, state = run_router_v2_intraday(snap, {EGC45_EVO: signal(symbols[:1]), TFD45: signal(symbols[1:3])}, ledger, {}, cfg)
    assert sum(amounts(decision, EGC45_EVO)) == pytest.approx(40000)
    assert sum(amounts(decision, TFD45)) == pytest.approx(10000)
    assert max(amounts(decision, TFD45)) <= 15000
    next_snap = replace(snap, trade_date='2026-11-17', prior_trade_date=snap.trade_date, asof_ts='2026-11-17T09:45:45')
    drained, _ = run_router_v2_intraday(next_snap, {TFD45: signal(symbols[3:4])}, ledger, state, cfg, drain_only=True)
    assert not ledger.positions
    assert all(t['side'] == 'SELL' for t in drained['execution']['trades'])
