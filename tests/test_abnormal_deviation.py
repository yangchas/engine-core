import pytest
from engine_core.sentiment_review.factors import (
    board_rule_for_symbol, build_board_ew_proxy_index, compute_abnormal_deviation_series,
)


def bars(symbol, prices):
    return {f'{i:02}': {symbol: {'close': price}} for i, price in enumerate(prices)}


def test_index_deduction_and_missing():
    data = bars('600001', [100, 100, 100, 128, 131])
    index = {'main': {f'{i:02}': v for i, v in enumerate([100, 100, 100, 110, 110])}}
    result = compute_abnormal_deviation_series(data, index)
    assert not result['03']['symbols']['600001']['abn_pos_triggered']
    assert result['04']['symbols']['600001']['abn_pos_triggered']
    assert result['04']['benchmark_mode'] == 'official'
    del index['main']['04']
    assert compute_abnormal_deviation_series(data, index)['04']['symbols']['600001']['sev_pos_triggered'] is None


def test_reset_counts_and_severe_thresholds():
    data = bars('300001', [100 * 1.2**i for i in range(31)])
    idx = {'growth': {d: 100 for d in data}}
    out = compute_abnormal_deviation_series(data, idx)
    assert [i for i in range(7) if out[f'{i:02}']['symbols']['300001']['abn_pos_triggered']] == [2, 4, 6]
    assert out['06']['symbols']['300001']['abn_pos_count_10d'] == 3
    assert out['06']['symbols']['300001']['sev_pos_triggered'] is True
    assert out['10']['symbols']['300001']['dev_10d_pct'] == pytest.approx((1.2**10-1)*100)
    assert out['30']['symbols']['300001']['dev_30d_pct'] == pytest.approx((1.2**30-1)*100)
    rule = board_rule_for_symbol('920001')
    assert (rule.sev_10d_pos, rule.sev_30d_pos) == (150, 300)
    north = bars('920001', [100] + [250]*10 + [400]*20)
    result = compute_abnormal_deviation_series(north, {'north': {d: 100 for d in north}})
    assert result['10']['symbols']['920001']['sev_pos_triggered'] is True
    assert result['30']['symbols']['920001']['sev_pos_triggered'] is True


def test_crowd_alert_and_proxy():
    data = {f'{i:02}': {s: {'close': (100 if i < 2 else 210 if s != '600003' or i >= 11 else 100)} for s in ('600001','600002','600003')} for i in range(12)}
    result = compute_abnormal_deviation_series(data, {'main': {d: 100 for d in data}})
    assert result['10']['sev_pos_trigger_count'] == 2
    assert result['10']['high_board_crowd_alert'] is False
    assert result['11']['sev_pos_trigger_symbols'] == ['600001', '600002', '600003']
    assert result['11']['high_board_crowd_alert'] is True
    assert compute_abnormal_deviation_series(data)['11']['benchmark_mode'] == 'board_ew_proxy'
    assert build_board_ew_proxy_index(data)['main']['02'] == pytest.approx(100 * (1.1+1.1+0)/3 + 100)


def test_growth_full_prefix_ranges():
    assert board_rule_for_symbol('302132').board == 'growth'
    assert board_rule_for_symbol('689009').board == 'growth'
