from dataclasses import replace

import pytest

from engine_core.strategy_engine.contracts import MarketSnapshot
from engine_core.strategy_engine.resonance import SymbioticResonanceSelector, ThemeSuccessionResonanceSelector, build_resonance_candidates


def record(day, entries):
    tiers = {str(i): {'ok': True, 'data': {'info': [[]]}} for i in range(1, 6)}
    for symbol, name, theme, streak in entries:
        row = [symbol, name, 0, '', 0, theme] + [0] * 9 + [streak]
        tiers[str(min(streak, 5))]['data']['info'][0].append(row)
    return {'trade_date': day, 'his_bans': tiers}


def inputs():
    dates = [f'2026-01-{i:02}' for i in range(1, 9)]
    leader, follower, peer = '600001', '600002', '600003'
    bars = {d: {s: {'open': 10, 'high': 10, 'low': 10, 'close': 10,
                        'pre_close': 10, 'volume_shares': 100} for s in (leader, follower, peer)} for d in dates}
    bars[dates[-1]][leader].update(open=10.4, high=11, low=10.4, close=11)
    bars[dates[-1]][follower].update(close=11, volume_shares=80)
    cache = [record(dates[-3], [(leader, '龙头', 'A', 1), (follower, '跟随', 'A', 1)]),
             record(dates[-2], [(leader, '龙头', 'A', 2), (peer, '同行', 'B', 2)]),
             record(dates[-1], [(leader, '龙头', 'A', 3), (follower, '跟随', 'A', 1)])]
    auction = {s: {'symbol': s, 'name': '公司', 'p25': 1, 'ask1_3005': 10, 'av1_3005': 100,
                   'in_key_monitoring': False} for s in (leader, follower, peer)}
    return bars, dates, cache, auction


def test_peer_weakness_and_missing_cache():
    bars, dates, cache, auction = inputs()
    assert not build_resonance_candidates(bars, dates, [], auction)
    assert len(build_resonance_candidates(bars, dates, cache, auction)) == 1
    bars[dates[-1]]['600003'].update(open=10.5, close=11)
    assert not build_resonance_candidates(bars, dates, cache, auction)
    cache[-2] = record(dates[-2], [('600001', '龙头', 'A', 2)])
    assert len(build_resonance_candidates(bars, dates, cache, auction)) == 1


def snap(rows):
    return MarketSnapshot('2026-01-09', '2026-01-08', '2026-01-09T09:45:30', {}, [], [], {}, resonance_candidates=rows)


@pytest.mark.parametrize('unbuyable_field', ['ask1_3005', 'av1_3005'])
def test_resonance_top_k_does_not_replace_unbuyable(unbuyable_field):
    rows = [dict(symbol=f'60000{i}', vol_ratio_5d=i / 10, leader_auc_gap=5,
                 ask1_3005=10, av1_3005=100) for i in range(1, 5)]
    rows[0][unbuyable_field] = 0
    for selector in (SymbioticResonanceSelector(), SymbioticResonanceSelector(True)):
        candidates = [dict(row, leader_streak=3) for row in rows]
        assert [pick[0] for pick in selector.select(snap(candidates)).picks] == ['600002', '600003']


@pytest.mark.parametrize('unbuyable_field', ['ask1_3005', 'av1_3005'])
def test_theme_succession_top_k_does_not_replace_unbuyable(unbuyable_field):
    rows = [dict(symbol=f'60000{i}', theme_follower=True, leader_auc_gap=5-i,
                 p25=2, amt25_yuan=2, prev_amt25_yuan=1, ask1_3005=10, av1_3005=100)
            for i in range(1, 5)]
    rows[0][unbuyable_field] = 0
    assert [pick[0] for pick in ThemeSuccessionResonanceSelector().select(snap(rows)).picks] == ['600002', '600003']


def test_variants_veto_monitoring_and_ranking():
    bars, dates, cache, auction = inputs()
    row = build_resonance_candidates(bars, dates, cache, auction)[0]
    three, clean = SymbioticResonanceSelector(True), SymbioticResonanceSelector()
    assert len(three.select(snap([row])).picks) == len(clean.select(snap([row])).picks) == 1
    for changes in ({'leader_auc_gap': 0}, {'leader_auc_gap': -9.83}, {'in_key_monitoring': True}):
        assert not three.select(snap([{**row, **changes}])).picks
        assert not clean.select(snap([{**row, **changes}])).picks
    assert not three.select(snap([{**row, 'leader_streak': 4}])).picks
    assert clean.select(snap([{**row, 'leader_streak': 4, 'vol_ratio_5d': 1.0}])).picks
    assert not clean.select(snap([{**row, 'vol_ratio_5d': 1.01}])).picks
    rows = [{**row, 'symbol': f'60000{i}', 'vol_ratio_5d': v} for i, v in enumerate([.8, .1, .4, .2], 4)]
    assert [p[0] for p in clean.select(snap(rows)).picks] == ['600005', '600007', '600006']


def test_leader_tie_break_before_strategy_filter():
    bars, dates, cache, auction = inputs()
    for day in dates:
        bars[day]['600004'] = dict(bars[day]['600001'])
    auction['600004'] = {**auction['600001'], 'symbol': '600004'}
    cache[0] = record(dates[-3], [('600001', '龙头', 'A', 1), ('600004', '龙头二', 'A', 1), ('600002', '跟随', 'A', 1)])
    cache[1] = record(dates[-2], [('600001', '龙头', 'A', 2), ('600004', '龙头二', 'A', 2), ('600003', '同行', 'B', 2)])
    assert build_resonance_candidates(bars, dates, cache, auction)[0]['leader'] == '600001'
    # A taller qualifying leader wins even when the shorter leader has a lower symbol.
    cache.insert(0, record(dates[-4], [('600004', '龙头二', 'A', 1), ('600002', '跟随', 'A', 1)]))
    cache[-2] = record(dates[-2], [('600001', '龙头', 'B', 2), ('600004', '龙头二', 'A', 3), ('600003', '同行', 'C', 2)])
    result = build_resonance_candidates(bars, dates, cache, auction)
    assert result[0]['leader'] == '600004' and result[0]['leader_streak'] == 4
    assert not SymbioticResonanceSelector(True).select(snap(result)).picks
