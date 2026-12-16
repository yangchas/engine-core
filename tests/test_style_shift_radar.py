from pathlib import Path
from statistics import mean, median

from engine_core.strategy_engine import market_evolution as evolution


HISTORY = Path('/home/exedev/core-data/shadow_strategies/market_evolution_history.jsonl')


def test_real_history_radar_windows_and_pit():
    rows = evolution.load_evolution_history(HISTORY)
    cutoff = rows[-2]['trade_date']
    eligible = sorted((r for r in rows if r['trade_date'] <= cutoff), key=lambda r: r['trade_date'])
    radar = evolution.compute_style_shift_radar(rows, cutoff)
    assert radar == evolution.compute_style_shift_radar(eligible, cutoff)
    for label, window in (('5d', eligible[-5:]), ('20d', eligible[-20:])):
        assert radar[label]['ylu_withdraw_rate'] == mean(r['ylu_withdraw_rate'] for r in window if r.get('ylu_withdraw_rate') is not None)
        assert radar[label]['hp_45_top5_net_yi_median'] == median(r['hp_45_top5_net_yi'] for r in window if r.get('hp_45_top5_net_yi') is not None)
    summary = evolution.latest_evolution_summary(HISTORY, cutoff, window=1)
    assert len(summary['recent']) == 1
    assert summary['style_shift_radar'] == radar


def test_short_real_history_and_board(monkeypatch):
    from engine_core import email_board
    rows = evolution.load_evolution_history(HISTORY)[:3]
    cutoff = rows[-1]['trade_date']
    radar = evolution.compute_style_shift_radar(rows, cutoff)
    assert radar['5d']['days'] == radar['20d']['days'] == 3
    monkeypatch.setattr(evolution, 'latest_evolution_summary', lambda *a, **kw: {
        'latest': rows[-1], 'recent': rows, 'next_day_bias': 'NEUTRAL', 'style_shift_radar': radar})
    assert '风格迁移雷达（5D vs 20D）' in email_board._render_market_evolution_section(cutoff)
