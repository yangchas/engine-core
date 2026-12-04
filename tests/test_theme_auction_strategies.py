from engine_core.strategy_engine.engine import all_strategy_specs


def test_theme_auction_registration():
    specs = {spec.name: spec for spec in all_strategy_specs()}
    for name in ('theme_peer_relay_0925', 'theme_funnel_1b2b_0925'):
        spec = specs[name]
        assert not spec.enabled
        assert spec.category == 'auction'
        assert spec.buy_quotes_attr == 'quotes_093005'
        assert spec.sell_quotes_attr == 'quotes_094500'
        assert spec.buy_before_sell


def test_theme_strategy_chinese_names_in_auction_email():
    from engine_core.strategy_engine.mailer import build_auction_preopen_email, RECIPIENT
    names = ('theme_peer_relay_0925', 'theme_funnel_1b2b_0925')
    payload = {'strategies': [{'name': name, 'status': 'empty', 'picks': []} for name in names]}
    msg = build_auction_preopen_email('2026-11-03', payload, recipients=[RECIPIENT])
    body = msg.get_body(preferencelist=('html',)).get_content()
    assert '09:26' in body
    assert '竞价同伴共振接力' in body
    assert '漏斗首板二板多因子' in body


def test_missing_members_keeps_real_tick_features_unknown():
    import json
    from pathlib import Path
    from engine_core.strategy_engine.adapters import _theme_auction_features
    path = Path(__file__).parent / 'fixtures/real/td_stock_tick_2026-11-12_600103_092500_092600_0923.json'
    raw = json.loads(path.read_text())
    quote = dict(zip(raw['columns'], raw['rows'][0]))
    symbol = quote['symbol']
    candidates = [{'symbol': symbol, 'pos20_prev': None}]
    _theme_auction_features(candidates, None, {}, {symbol: quote}, {}, {}, None)
    row = candidates[0]
    assert row['in_top10_theme'] is False
    assert row['theme_label'] is None
    assert row['theme_loo_up_ratio'] is None
    assert row['late_auc_lift'] is None


def test_auction_subject_uses_chinese_name_for_real_tick_pick():
    import json
    from pathlib import Path
    from engine_core.strategy_engine.mailer import build_auction_preopen_email, RECIPIENT
    path = Path(__file__).parent / 'fixtures/real/td_stock_tick_2026-11-12_600103_092500_092600_0923.json'
    raw = json.loads(path.read_text())
    quote = dict(zip(raw['columns'], raw['rows'][0]))
    pick = {'symbol': quote['symbol'], 'price25': quote['px_milli'] / 1000,
            'p25': 100 * (quote['px_milli'] / quote['pc_milli'] - 1), 'amt25_yuan': quote['amt_yuan']}
    for strategy, chinese in (('theme_peer_relay_0925', '竞价同伴共振接力'),
                              ('theme_funnel_1b2b_0925', '漏斗首板二板多因子')):
        message = build_auction_preopen_email('2026-11-12',
            {'strategies': [{'name': strategy, 'status': 'buy', 'picks': [pick]}]}, recipients=[RECIPIENT])
        assert chinese in str(message['Subject'])


def test_missing_panorama_and_ladder_remain_unknown():
    from pathlib import Path
    from engine_core.strategy_engine.adapters import _read_theme_panorama, _read_ladder_partition
    root = Path(__file__).parent / 'fixtures/real/core_artifacts/c639'
    assert _read_theme_panorama(root, '1900-01-01') == {}
    assert _read_ladder_partition(root, '1900-01-01') is None


def test_panorama_availability_cutoff(monkeypatch):
    from datetime import datetime
    from engine_core.strategy_engine import adapters

    seen = []
    def capture_cutoff(root, dataset, day, cutoff):
        seen.append(datetime.fromisoformat(cutoff))
        return None

    monkeypatch.setattr(adapters, '_read_partition', capture_cutoff)
    adapters._read_theme_panorama(None, '2026-12-04')
    cutoff, = seen
    assert datetime.fromisoformat('2026-12-04T09:27:15+08:00') <= cutoff
    assert datetime.fromisoformat('2026-12-04T09:29:00+08:00') == cutoff
    assert datetime.fromisoformat('2026-12-04T09:29:01+08:00') > cutoff
