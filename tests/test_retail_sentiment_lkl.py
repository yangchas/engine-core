from pathlib import Path
from types import SimpleNamespace

import pytest

from engine_core.strategy_engine.regime import LklSpaceDragonRegime, LklFirstBreakRegime


@pytest.mark.parametrize('sentiment,space,first', [
    ('EUPHORIA_BRAKE', .35, .5), ('NORMAL', .65, 1.),
    ('DESPAIR_BOOST', 1., 1.), (None, 1., 1.),
])
def test_lkl_weights(sentiment, space, first):
    snapshot = SimpleNamespace(lkl_meta={'height_vs_brk4_bucket': 'NO_PRIOR',
                                          'mkt_ge80_10d_cnt_t1': 0,
                                          'retail_sentiment': sentiment})
    a, b = LklSpaceDragonRegime().detect(snapshot), LklFirstBreakRegime().detect(snapshot)
    assert (a.target_exposure, a.max_single_weight) == (space, space)
    assert (b.target_exposure, b.max_single_weight) == (first, first)
    assert a.metrics['retail_sentiment'] == sentiment
    assert a.metrics['retail_sentiment_factor'] == space
    assert b.metrics['retail_sentiment'] == sentiment
    assert b.metrics['retail_sentiment_factor'] == first


def test_history_is_strictly_before_trade_date():
    from engine_core.strategy_engine.market_evolution import compute_retail_sentiment_state
    from engine_core.strategy_engine.market_evolution import load_evolution_history
    path = next((Path(__file__).parent / 'fixtures/real').glob('market_evolution_history_2026-12-16_*.jsonl'))
    rows = load_evolution_history(path)
    day = rows[-5]['trade_date']
    assert compute_retail_sentiment_state(rows, day) == compute_retail_sentiment_state(rows[:-5], day)
    assert compute_retail_sentiment_state(rows[:9], rows[10]['trade_date']) == 'INSUFFICIENT_HISTORY'


@pytest.mark.parametrize('day,expected', [
    ('2026-10-26', 'NORMAL'), ('2026-10-28', 'DESPAIR_BOOST'),
    ('2026-11-06', 'EUPHORIA_BRAKE'),
])
def test_real_history_tiers(day, expected):
    from engine_core.strategy_engine.market_evolution import compute_retail_sentiment_state
    from engine_core.strategy_engine.market_evolution import load_evolution_history
    path = next((Path(__file__).parent / 'fixtures/real').glob('market_evolution_history_2026-12-16_*.jsonl'))
    assert compute_retail_sentiment_state(load_evolution_history(path), day) == expected


def test_missing_history_falls_back_to_normal():
    from engine_core.strategy_engine.adapters import _lkl_retail_sentiment
    assert _lkl_retail_sentiment(None, '2026-12-17') == 'NORMAL'


def test_egc45_ignores_lkl_sentiment():
    from dataclasses import replace
    from test_egc45_strategy import make_snapshot, spec
    snap = make_snapshot()
    before = spec().regime.detect(snap)
    for state in ('NORMAL', 'EUPHORIA_BRAKE', 'DESPAIR_BOOST'):
        assert spec().regime.detect(replace(snap, lkl_meta={'retail_sentiment': state})) == before


@pytest.mark.live
def test_live_ledger_contract():
    from engine_core.strategy_engine.adapters import _lkl_retail_sentiment
    from engine_core.strategy_engine.market_evolution import load_evolution_history, compute_retail_sentiment_state
    path = Path('/home/exedev/core-data/shadow_strategies/market_evolution_history.jsonl')
    rows = load_evolution_history(path)
    assert len(rows) >= 10
    assert all(row.get('trade_date') for row in rows)
    assert _lkl_retail_sentiment(path.parent, '2026-12-17') == compute_retail_sentiment_state(rows, '2026-12-17')
