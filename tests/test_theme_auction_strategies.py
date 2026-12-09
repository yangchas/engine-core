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
        assert str(message['Subject']) == f'【09:26 竞价策略】{chinese}买点1只({pick["symbol"]})'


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


def test_unmapped_first_board_does_not_invalidate_theme_count():
    """Cross-date recorded inputs exercise composition, not a historical market replay."""
    import gzip
    import json
    from pathlib import Path
    from engine_core.auction_theme_buckets import build_hot_theme_buckets, normalize_theme_label
    from engine_core.auction_theme_cards import non_theme_reason
    from engine_core.strategy_engine.adapters import _theme_auction_features
    from engine_core.strategy_engine.contracts import MarketSnapshot
    from engine_core.strategy_engine.selector import ThemeFunnel1B2B0925Selector

    root = Path(__file__).parent / 'fixtures/real'
    pool = json.loads((root / 'c1147/limit_up_pool_1112_formal.json').read_text())['rows']
    with gzip.open(root / 'core_artifacts/c594/plate_members/2026-10-28/current/rows.jsonl.gz', 'rt') as f:
        members = [json.loads(line) for line in f]
    auction = json.loads((root / 'c1254/auction.json').read_text())
    with gzip.open(root / 'core_artifacts/c594/daily_kline/2026-10-28/C582-formal/rows.jsonl.gz', 'rt') as f:
        bars = {r['symbol']: r for r in map(json.loads, f)}
    labels = {}
    for row in members:
        for raw in str(row.get('plate_member_label') or '').replace('、', ',').split(','):
            label = normalize_theme_label(raw)
            if label and not non_theme_reason(label, extended=True):
                labels.setdefault(row['symbol'], label)
                break
    ticks = {s: {'px_milli': q['price_milli'], 'pc_milli': q['pre_close_milli']}
             for s, q in auction.items() if q.get('price_milli') and q.get('pre_close_milli')}
    stock_plates = {}
    for member in members:
        stock_plates.setdefault(member['symbol'], []).append(member)
    auction_rows = [dict(q, symbol=s) for s, q in auction.items()]
    with gzip.open(root / 'auction_baseline_20261106/td_rows.jsonl.gz', 'rt') as f:
        baseline = [dict(date=r['trade_date'][:4] + '-' + r['trade_date'][4:6] + '-' + r['trade_date'][6:],
                         symbol=r['symbol'], auction_amount_yuan=r['match_amt_yuan'])
                    for r in map(json.loads, f) if r.get('auction_tag') == '0925']
    product = build_hot_theme_buckets(auction_rows, stock_plates, [], [], trade_date='2026-11-16',
                                      auction_baseline_rows=baseline)
    themes = {r['name']: r for r in product['curated_themes']}
    board = [r for r in pool if r.get('lb_days') == 1 and r['symbol'] in labels]
    candidate = next(r for r in board if labels[r['symbol']] in themes
                     and themes[labels[r['symbol']]].get('crowding_multiple') is not None
                     and themes[labels[r['symbol']]]['crowding_multiple'] <= 2
                     and r['symbol'] in ticks and r['symbol'] in bars
                     and not r['symbol'].startswith(('4', '8', '92'))
                     and r.get('name') and 'ST' not in r['name'].upper() and '退' not in r['name']
                     and bars[r['symbol']].get('high') is not None and bars[r['symbol']].get('low') is not None
                     and bars[r['symbol']]['high'] > bars[r['symbol']]['low']
                     and sum(s != r['symbol'] and labels.get(s) == labels[r['symbol']] for s in ticks) >= 3)
    symbol, label = candidate['symbol'], labels[candidate['symbol']]
    unmatched = next(r for r in board if labels[r['symbol']] != label)
    members = [r for r in members if r['symbol'] != unmatched['symbol']]
    # lb_days is the recorded pool's consecutive-board field, projected to ladder schema.
    ladder = [dict(r, streak_n=r.get('lb_days')) for r in pool]
    assert all(r['streak_n'] is not None for r in ladder)
    expected = sum(r['streak_n'] == 1 and labels.get(r['symbol']) == label for r in ladder)
    bar = bars[symbol]
    pos = 100 * (bar['close'] - bar['low']) / (bar['high'] - bar['low'])
    row = {'symbol': symbol, 'name': candidate['name'], 'pos20_prev': pos,
           'price25': ticks[symbol]['px_milli'] / 1000}
    _theme_auction_features([row], {'rows': members}, themes, ticks, ticks, {symbol: 1}, ladder)
    assert row['theme_t1_1b_cnt'] == expected > 0
    snapshot = MarketSnapshot('2026-11-16', '2026-11-12', '2026-11-16T09:25:00+08:00', {}, {}, [], {}, auction_candidates=[row])
    assert ThemeFunnel1B2B0925Selector().select(snapshot).picks[0][0] == symbol
    _theme_auction_features([row], {'rows': members}, themes, ticks, ticks, {symbol: 1}, None)
    assert row['theme_t1_1b_cnt'] is None
    damaged = [dict(r) for r in ladder]
    damaged[-1]['streak_n'] = None
    _theme_auction_features([row], {'rows': members}, themes, ticks, ticks, {symbol: 1}, damaged)
    assert row['theme_t1_1b_cnt'] is None
