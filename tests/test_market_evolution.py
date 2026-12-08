import pytest

from engine_core.strategy_engine.market_evolution import (
    compute_evolution_scores, load_evolution_history, save_evolution_history,
)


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
    assert scored[1]['axis1_prior_exhaustion'] == (0.6 + 1.0 + 0.5) / 3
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
            {'trade_date': '2026-12-08', 'is_complete_eod': True, 'value': 456}]
    save_evolution_history(path, rows)
    def unexpected(*args, **kwargs):
        pytest.fail('TD must not be accessed')
    monkeypatch.setattr('engine_core.sentiment_review.adapters.td_reader.TDReader', unexpected)
    assert evo.update_market_evolution_history(config, path, '2026-12-08') == rows[1]
    assert load_evolution_history(path) == rows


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
