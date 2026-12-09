import json
from types import SimpleNamespace

import pytest

from engine_core.strategy_engine.market_evolution import (
    compute_evolution_scores, load_evolution_history, save_evolution_history,
)


@pytest.mark.live
def test_inertia_real_history_causal_transitions():
    from pathlib import Path
    root = Path('/home/exedev/core-data/shadow_strategies')
    history = load_evolution_history(root / 'market_evolution_history.jsonl')
    macro = load_evolution_history(root / 'macro_regime_history.jsonl')
    temps = {row['trade_date']: row.get('eod_temp') for row in macro}
    scored = {row['trade_date']: row for row in compute_evolution_scores(history, macro_eod_temps=temps)}
    assert scored['2026-12-04']['regime_inertia_break'] == 'DOWN_BREAK'
    assert scored['2026-12-07']['regime_inertia_prev'] == 'RETREAT_INERTIA'
    assert scored['2026-12-08']['regime_inertia_break'] == 'UP_ICEBREAK'
    assert scored['2026-12-09']['regime_inertia_prev'] == 'ROTATION_INERTIA'
    if scored['2026-12-09'].get('is_complete_eod') is not True:
        assert scored['2026-12-09']['regime_inertia_next'] is None
        assert scored['2026-12-09']['regime_inertia_break'] == 'INTRADAY_PENDING'
    assert scored['2026-12-09']['router_quadrant'] == 'QUAD_D_CASH'
    from engine_core.strategy_engine.mailer import _render_evolution_banner
    html, text = _render_evolution_banner({'latest': scored['2026-12-09']}, trade_date='2026-12-09')
    assert '情绪惯性：温和轮动' in text
    assert '开盘象限：弱流抽血（空仓避险）' in text
    assert '<table' not in html and '未知' not in html


def test_scores_only_use_prior_days():
    records = [
        {'trade_date': '2026-12-07', 'is_complete_eod': True,
         'eod_distress_score': 0.6, 'eod_was_bull_trap': True},
        {'trade_date': '2026-12-08', 'is_complete_eod': False,
         'pain_prev1': 40, 'y2bp_45': -5, 'clean_div45': 3.5},
    ]
    scored = compute_evolution_scores(records)
    assert scored[0]['axis1_prior_exhaustion'] is None
    assert scored[1]['prev1_distress'] == 0.6
    assert scored[1]['axis1_prior_exhaustion'] == round((0.6 + 1.0 + 0.5) / 3, 4)
    assert scored[1]['axis2_old_surrender'] == 1.0
    assert scored[1]['evolution_alert'] == 'DIV45_BLEED'
    assert 'prev1_distress' not in records[1]


@pytest.mark.parametrize(('inputs', 'expected'), [
    ({'clean_div45': 3.5, 'yhot_top3_45': 6}, 'DIV45_BLEED'),
    ({'yhot_top3_45': 6}, 'OLD_HOT_CLIMAX'),
    ({'hp_45_top5_net_yi': 24}, 'WEAK_FLOW_CAUTION'),
    ({'y2bp_45': -5}, 'CAPITULATION_CLEARING'),
    ({}, 'NORMAL'),
])
def test_alert_precedence(inputs, expected):
    prior = {'trade_date': '2026-12-07', 'is_complete_eod': True,
             'eod_distress_score': .8, 'eod_was_bull_trap': True}
    row = {'trade_date': '2026-12-08', **inputs}
    assert compute_evolution_scores([prior, row])[1]['evolution_alert'] == expected


def test_incomplete_prior_close_does_not_supply_eod_lags():
    prior = {'trade_date': '2026-12-07', 'is_complete_eod': False,
             'eod_distress_score': .9, 'y_intraday_45_c': -3,
             'eod_was_bull_trap': True}
    scored = compute_evolution_scores([prior, {'trade_date': '2026-12-08'}])[1]
    assert scored['prev1_distress'] is None
    assert scored['prev1_aft_ret'] is None
    assert scored['prev1_was_bull_trap'] is None
    assert scored['clearing_score'] is None


def test_history_roundtrip_converts_nonfinite_to_null(tmp_path):
    path = tmp_path / 'history.jsonl'
    save_evolution_history(path, [{'trade_date': '2026-12-08', 'value': float('nan')}])
    assert load_evolution_history(path) == [{'trade_date': '2026-12-08', 'value': None}]
    assert not path.with_suffix('.jsonl.tmp').exists()


@pytest.mark.parametrize(('latest', 'expected'), [
    ({'clearing_score': .45, 'evolution_alert': 'DIV45_BLEED'}, 'BULLISH_CLEAR'),
    ({'axis2_old_surrender': .25}, 'BULLISH_CLEAR'),
    ({'evolution_alert': 'OLD_HOT_CLIMAX'}, 'CAUTION_OVERHEAT'),
    ({}, 'NEUTRAL'),
])
def test_latest_summary_bias_and_date_cutoff(tmp_path, latest, expected):
    from engine_core.strategy_engine.market_evolution import latest_evolution_summary
    path = tmp_path / 'history.jsonl'
    save_evolution_history(path, [
        {'trade_date': '2026-12-07', **latest},
        {'trade_date': '2026-12-09', 'clearing_score': 1},
    ])
    summary = latest_evolution_summary(path, '2026-12-08')
    assert summary['next_day_bias'] == expected
    assert summary['latest']['trade_date'] == '2026-12-07'
    assert len(summary['recent']) == 1


def test_update_missing_config_avoids_td(tmp_path, monkeypatch):
    from engine_core.strategy_engine import market_evolution as evo
    def unexpected(*args, **kwargs):
        pytest.fail('TD must not be accessed')
    monkeypatch.setattr('engine_core.sentiment_review.adapters.td_reader.TDReader', unexpected)
    assert evo.update_market_evolution_history(tmp_path / 'missing', tmp_path / 'out', '2026-12-08') is None


def test_update_completed_day_preserves_old_history_without_td(tmp_path, monkeypatch):
    from engine_core.strategy_engine import market_evolution as evo
    config = tmp_path / 'config'
    config.touch()
    path = tmp_path / 'history.jsonl'
    rows = [{'trade_date': '2026-09-29', 'is_complete_eod': True, 'value': 123},
            {'trade_date': '2026-12-08', 'is_complete_eod': True, 'value': 456,
             'regime_inertia_prev': 'ROTATION_INERTIA'}]
    save_evolution_history(path, rows)
    def unexpected(*args, **kwargs):
        pytest.fail('TD must not be accessed')
    monkeypatch.setattr('engine_core.sentiment_review.adapters.td_reader.TDReader', unexpected)
    assert evo.update_market_evolution_history(config, path, '2026-12-08') == rows[1]
    assert load_evolution_history(path) == rows


def test_completed_day_missing_inertia_is_recomputed_without_td(tmp_path, monkeypatch):
    from engine_core.strategy_engine import market_evolution as evo
    config = tmp_path / 'config'
    config.touch()
    path = tmp_path / 'history.jsonl'
    save_evolution_history(path, [{'trade_date': '2026-12-08', 'is_complete_eod': True}])
    def unexpected(*args, **kwargs):
        pytest.fail('TD must not be accessed')
    monkeypatch.setattr('engine_core.sentiment_review.adapters.td_reader.TDReader', unexpected)
    result = evo.update_market_evolution_history(config, path, '2026-12-08')
    assert result['regime_inertia_prev'] == 'ROTATION_INERTIA'
    assert load_evolution_history(path) == [result]


@pytest.mark.live
def test_update_live_intraday_contract(tmp_path):
    from engine_core.strategy_engine.market_evolution import update_market_evolution_history
    rec = update_market_evolution_history('/home/exedev/validation/operator-runs/taos-cfg',
                                          tmp_path / 'evo.jsonl', '2026-12-08', intraday_only=True)
    assert abs(rec['clean_div45'] - (-1.8663)) < 0.01
    assert rec['name_source'] == 'td_stock_static_as_of'
    assert '301661' in rec['excluded_top50_ipos']
    assert rec['is_complete_eod'] is False
    assert rec['eod_distress_score'] is None
    assert rec['hp_45_top5_net_yi'] is not None
    assert rec['extreme_radar_tag'] == 'BOT_CLEAR'
    assert any('四川长虹' in hit for hit in rec['extreme_radar_hits'])
    _check_real_radar_render(rec, tmp_path, '熊底真出清')
    for field in ('core_ld_pry_w', 'ld_peak_pry_ratio', 'yld_45'):
        damaged = dict(rec, **{field: None}, active_dump_impulse_volnorm=None)
        assert compute_evolution_scores([damaged])[0]['extreme_radar_tag'] != 'BOT_CLEAR'


def _check_real_radar_render(rec, tmp_path, label):
    from engine_core.email_board import _render_market_evolution_section
    from engine_core.strategy_engine.mailer import _render_evolution_banner
    summary = {'latest': rec, 'recent': [rec], 'next_day_bias': 'NEUTRAL'}
    html, text = _render_evolution_banner(summary)
    assert label in html and label in text and '<table' not in html
    assert '\n极值雷达：' in text
    path = tmp_path / 'shadow_strategies' / 'market_evolution_history.jsonl'
    save_evolution_history(path, [rec])
    import os
    previous = os.environ.get('CORE_DATA_ROOT')
    try:
        os.environ['CORE_DATA_ROOT'] = str(tmp_path)
        assert label in _render_market_evolution_section(rec['trade_date'])
    finally:
        if previous is None:
            os.environ.pop('CORE_DATA_ROOT', None)
        else:
            os.environ['CORE_DATA_ROOT'] = previous
    normal = dict(rec, extreme_radar_tag='NONE')
    html, text = _render_evolution_banner(dict(summary, latest=normal))
    assert '极值雷达' not in html and '极值雷达' not in text
    save_evolution_history(path, [normal])
    try:
        os.environ['CORE_DATA_ROOT'] = str(tmp_path)
        assert '极值雷达' not in _render_market_evolution_section(rec['trade_date'])
    finally:
        if previous is None:
            os.environ.pop('CORE_DATA_ROOT', None)
        else:
            os.environ['CORE_DATA_ROOT'] = previous


@pytest.mark.live
@pytest.mark.parametrize(('day', 'tag', 'label'), [
    ('2026-12-07', 'TOP_DUMP_EXTREME', '反手砸盘极值'),
    ('2026-11-25', 'FAKE_BOT', '熊市假出清·防接飞刀'),
])
def test_real_extreme_radar_states(tmp_path, day, tag, label):
    import os
    from engine_core.strategy_engine.market_evolution import update_market_evolution_history
    rec = update_market_evolution_history(os.environ['TD_CONFIG'], tmp_path / 'evo.jsonl', day, intraday_only=True)
    assert rec['extreme_radar_tag'] == tag
    _check_real_radar_render(rec, tmp_path, label)


@pytest.mark.live
def test_historical_radar_missing_has_no_alert():
    from pathlib import Path
    from engine_core.strategy_engine.mailer import _render_evolution_banner
    rows = load_evolution_history(Path('/home/exedev/core-data/shadow_strategies/market_evolution_history.jsonl'))
    row = compute_evolution_scores([rows[-1]])[0]
    assert row['extreme_radar_tag'] == 'NONE'
    html, text = _render_evolution_banner({'latest': row})
    assert '极值雷达' not in html and '极值雷达' not in text


def test_cli_all_disabled_avoids_evolution_and_td(tmp_path, monkeypatch):
    from engine_core.strategy_engine import cli
    from engine_core.strategy_engine.engine import all_strategy_specs
    from engine_core.strategy_engine.unified_portfolio import UNIFIED_PORTFOLIO_NAME
    names = [spec.name for spec in all_strategy_specs()] + [UNIFIED_PORTFOLIO_NAME]
    (tmp_path / 'strategies.json').write_text(json.dumps({name: {'enabled': False} for name in names}))
    def unexpected(*args, **kwargs):
        pytest.fail('disabled strategies must not access evolution or TD')
    monkeypatch.setattr(cli, 'update_market_evolution_history', unexpected, raising=False)
    monkeypatch.setattr('engine_core.sentiment_review.adapters.td_reader.TDReader', unexpected)
    assert cli.main(['shadow-run', '--trade-date', '2026-01-12', '--td-config', str(tmp_path), '--shadow-dir', str(tmp_path)]) is None


def test_cli_shadow_run_isolates_evolution_failure(tmp_path, monkeypatch, capsys):
    from engine_core.strategy_engine import cli
    from engine_core.strategy_engine.engine import default_strategy_specs
    from test_strategy_engine import snapshot
    calls = []
    def fail(*args, **kwargs):
        calls.append((args, kwargs))
        raise RuntimeError('boom')
    monkeypatch.setattr(cli, 'update_market_evolution_history', fail, raising=False)
    monkeypatch.setattr(cli, 'load_live_shadow_snapshot', lambda *a, **k: snapshot())
    assert cli.main(['shadow-run', '--trade-date', '2026-01-12', '--td-config', str(tmp_path), '--shadow-dir', str(tmp_path)]) is None
    assert calls == [((str(tmp_path), tmp_path / 'market_evolution_history.jsonl', '2026-01-12'), {'intraday_only': True})]
    assert all((tmp_path / (spec.name + '.json')).exists() for spec in default_strategy_specs())
    assert '[evolution_warn]' in capsys.readouterr().err


def test_cli_shadow_eod_isolates_evolution_failure(tmp_path, monkeypatch, capsys):
    from engine_core.strategy_engine import cli, SingleAccountLedger
    from engine_core.strategy_engine.engine import default_strategy_specs
    spec = default_strategy_specs()[0]
    state = tmp_path / (spec.name + '.json')
    state.write_text(json.dumps({'last_trade_date': '2026-01-12', 'ledger': SingleAccountLedger().to_dict()}))
    calls = []
    def fail(*args, **kwargs):
        calls.append((args, kwargs))
        raise RuntimeError('boom')
    monkeypatch.setattr(cli, 'update_market_evolution_history', fail, raising=False)
    monkeypatch.setattr(cli, 'update_macro_regime_history', lambda *a, **k: [])
    monkeypatch.setattr('engine_core.sentiment_review.adapters.td_reader.TDReader', lambda **k: SimpleNamespace(read=lambda *a: []))
    assert cli.main(['shadow-eod', '--trade-date', '2026-01-12', '--td-config', str(tmp_path), '--shadow-dir', str(tmp_path)]) is None
    assert calls == [((str(tmp_path), tmp_path / 'market_evolution_history.jsonl', '2026-01-12'), {'intraday_only': False})]
    assert json.loads(state.read_text())['last_eod_date'] == '2026-01-12'
    assert (tmp_path / 'daily_summary' / '2026-01-12.json').exists()
    assert '[evolution_warn]' in capsys.readouterr().err


def test_cli_sync_evolution_history(tmp_path, monkeypatch, capsys):
    from engine_core.strategy_engine import cli
    calls = []
    monkeypatch.setattr(cli, 'update_market_evolution_history', lambda *a, **k: calls.append((a, k)) or {'trade_date': '2026-12-07'}, raising=False)
    cli.main(['sync-evolution-history', '--td-config', str(tmp_path), '--out', str(tmp_path / 'out'), '--trade-date', '2026-12-07', '--sync-all', '--force'])
    assert calls == [((str(tmp_path), str(tmp_path / 'out'), '2026-12-07'), {'intraday_only': False, 'sync_all': True, 'force': True})]
    assert '2026-12-07' in capsys.readouterr().out


@pytest.mark.live
def test_update_live_eod_contract(tmp_path):
    from engine_core.strategy_engine.market_evolution import update_market_evolution_history
    rec = update_market_evolution_history('/home/exedev/validation/operator-runs/taos-cfg', tmp_path / 'evo_eod.jsonl', '2026-12-07', intraday_only=False)
    assert rec['is_complete_eod'] is True
    assert rec['eod_was_bull_trap'] == 1
    assert rec['eod_distress_score'] is not None and rec['eod_distress_score'] > 0.7
    assert rec['y_intraday_45_c'] is not None and rec['y_intraday_45_c'] < 0
    assert rec['post45_hp_1500_top5_net_yi'] is not None


@pytest.mark.parametrize(('alert', 'label'), [
    ('DIV45_BLEED', '大票抽血背离警报'), ('OLD_HOT_CLIMAX', '老热高潮慎追'),
    ('WEAK_FLOW_CAUTION', '弱流慎追(净流<25亿)'), ('CAPITULATION_CLEARING', '旧王摆烂真出清'),
    ('NORMAL', '常规轮动'),
])
def test_intraday_evolution_banner(alert, label):
    from test_egc45_strategy import NAME, make_snapshot
    from engine_core.strategy_engine.engine import StrategyEngine, all_strategy_specs
    from engine_core.strategy_engine.ledger import SingleAccountLedger
    from engine_core.strategy_engine.mailer import build_intraday_shadow_email, RECIPIENT
    spec = next(s for s in all_strategy_specs() if s.name == NAME)
    record = StrategyEngine(spec, SingleAccountLedger(cost_bps=0)).run_intraday(make_snapshot())
    build = lambda **kw: build_intraday_shadow_email('2026-11-27', {NAME: record}, recipients=[RECIPIENT], **kw)
    assert [p.get_content() for p in build().iter_parts()] == [p.get_content() for p in build(evolution_summary=None).iter_parts()]
    summary = {'latest': {'trade_date': '2026-11-27', 'evolution_alert': alert, 'prev1_distress': None, 'clean_div45': 0}, 'next_day_bias': 'NEUTRAL'}
    msg = build(evolution_summary=summary)
    for part in ('plain', 'html'):
        body = msg.get_body(preferencelist=(part,)).get_content()
        assert all(x not in body for x in ('<table', '<pre>', '未知'))
        assert all(x in body for x in ('前序恶化', '旧2B+/昨热45', '出清分', '中性轮动', '—'))
        assert label.replace('<', '&lt;') in body if part == 'html' else label in body
    assert '前序恶化' not in build().get_body(preferencelist=('html',)).get_content()


@pytest.mark.live
def test_real_evolution_precision_and_date_guard(monkeypatch):
    from pathlib import Path
    from test_egc45_strategy import NAME, make_snapshot
    from engine_core import email_board
    from engine_core.strategy_engine.engine import StrategyEngine, all_strategy_specs
    from engine_core.strategy_engine.ledger import SingleAccountLedger
    from engine_core.strategy_engine.mailer import RECIPIENT, _render_evolution_banner, build_intraday_shadow_email

    rows = [row for row in load_evolution_history(Path('/home/exedev/core-data/shadow_strategies/market_evolution_history.jsonl')) if row['trade_date'] <= '2026-12-08']
    assert rows[-1]['trade_date'] == '2026-12-08'
    scored = compute_evolution_scores(rows)
    fields = ('wdr_2d_mean', 'aft_bleed_2d_sum', 'distress_delta_1d', 'axis1_prior_exhaustion',
              'axis2_old_surrender', 'axis3_intraday_reflow', 'clearing_score', 'bulltrap_risk_score')
    assert all(v == round(v, 4) for row in scored for k in fields if (v := row[k]) is not None)
    row = dict(rows[-1], clearing_score=0.7089055555555556, clean_div45=0.19486666666666666)
    summary = {'latest': row, 'recent': [row], 'next_day_bias': 'NEUTRAL'}
    html, line = _render_evolution_banner(summary)
    assert all(x in line and x in html for x in ('0.71', '0.19'))
    assert '0.7089055555555556' not in line and '0.19486666666666666' not in line
    monkeypatch.setenv('CORE_DATA_ROOT', '/home/exedev/core-data')
    close = email_board._render_market_evolution_section('2026-12-08')
    assert '0.71' in close and '0.19' in close
    assert '0.7089055555555556' not in close and '0.19486666666666666' not in close
    spec = next(s for s in all_strategy_specs() if s.name == NAME)
    record = StrategyEngine(spec, SingleAccountLedger(cost_bps=0)).run_intraday(make_snapshot())
    for day in ('2026-12-08', '2026-12-09'):
        msg = build_intraday_shadow_email(day, {NAME: record}, recipients=[RECIPIENT], evolution_summary=summary)
        for part in ('plain', 'html'):
            body = msg.get_body(preferencelist=(part,)).get_content()
            assert ('演化天气(2026-12-08)' in body) == (day == '2026-12-08')
            assert all(x not in body for x in ('<table', '<pre>', '未知'))


def test_close_evolution_section(tmp_path, monkeypatch):
    from engine_core.email_board import _render_market_evolution_section
    monkeypatch.setenv('CORE_DATA_ROOT', str(tmp_path))
    assert _render_market_evolution_section('2026-12-08') == ''
    path = tmp_path / 'shadow_strategies' / 'market_evolution_history.jsonl'
    rows = [{'trade_date': f'2026-12-0{i}', 'clearing_score': .6 if i == 5 else None,
             'evolution_alert': 'NORMAL', 'eod_was_bull_trap': False} for i in range(1, 6)]
    save_evolution_history(path, rows)
    body = _render_market_evolution_section('2026-12-08')
    assert all(row['trade_date'] in body for row in rows)
    assert all(x in body for x in ('close-evolution', '⑤ 近 5 日跨日情绪演化链与明日剧本', '偏多出清', '—', '无'))
    assert '未知' not in body


def test_cli_send_evolution_read_and_failure_isolation(tmp_path, monkeypatch):
    from dataclasses import dataclass
    from engine_core.strategy_engine import cli
    path = tmp_path / 'market_evolution_history.jsonl'
    save_evolution_history(path, [{'trade_date': '2026-12-08', 'clearing_score': .5}])
    (tmp_path / 'sample.jsonl').write_text(json.dumps({'trade_date': '2026-12-08'}) + '\n')
    monkeypatch.setattr(cli, '_email_shadow_names', lambda *a: ['sample'])
    calls = []
    monkeypatch.setattr(cli, 'build_intraday_shadow_email', lambda *a, **kw: calls.append(kw) or 'message')
    @dataclass
    class Receipt:
        sent: bool = True
    monkeypatch.setattr(cli, 'send_shadow_email', lambda message: Receipt())
    args = SimpleNamespace(trade_date='2026-12-08', email_to='example', subject_prefix=None)
    cli._send_from_logs(tmp_path, args, intraday=True)
    assert calls[-1]['evolution_summary']['next_day_bias'] == 'BULLISH_CLEAR'
    path.write_text('bad json')
    cli._send_from_logs(tmp_path, args, intraday=True)
    assert 'evolution_summary' not in calls[-1]
