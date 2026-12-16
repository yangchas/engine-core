"""Read-only loading of research artifacts; no market writes or broker access."""
import gzip
import pickle
from .contracts import MarketSnapshot

AUCTION_TICK_CUTOFF = '09:25:05'
T4500_TICK_CUTOFF = '09:45:05'


def load_dataset(path):
    # Research pickle files must be trusted: unpickling can execute code.
    with gzip.open(path, 'rb') as stream:
        return pickle.load(stream)


def raw_from_point(point):
    factors = point['factors']
    market, ext, ladder = factors['market_global'], factors['extremes'], factors['ladder_relay']
    two = ladder['2p']['avg_pct']
    return {'trade_date': point['trade_date'], 'time': '09:45',
            'up_ratio': market.get('up_ratio'), 'net_lu': ext['sealed_up'] - ext['sealed_down'],
            'top100_avg_pct': factors['top_amount_core'].get('avg_pct'),
            'yest_2p_avg_pct': two if two is not None else ladder['1b']['avg_pct'],
            'high_minus_low_pp': factors['leader_divergence'].get('high_minus_low_pp'),
            'yw_pp': market.get('yw_pp'), 'pos20_med': market.get('pos20_med'),
            'gap': factors['theme_competition'].get('top1_vs_top2_gap_pp')}


def history_records(dataset):
    records = []
    for day in dataset['intraday']:
        point = next((p for p in day['timepoints'] if p['time'] == '09:45'), None)
        if point:
            records.append(raw_from_point(point))
    return records


def snapshots_from_dataset(dataset, reader):
    """Convert an explicitly normalized snapshot dataset.

    Sentiment factor datasets alone do not contain candidate membership, names,
    09:25 quotes or prior landmine facts. Reject them rather than invent them.
    """
    records = dataset.get('strategy_snapshots')
    if records is None:
        raise ValueError('dataset lacks strategy_snapshots: candidate membership, names, 09:25 quotes and prior landmine facts are required')
    for record in records:
        yield MarketSnapshot(**record)


def extract_regime_history(dataset):
    return sorted(history_records(dataset), key=lambda row: row['trade_date'])


def _read_names(path):
    import json
    if path is None:
        paths = sorted(__import__('pathlib').Path('/home/exedev/core-data/stock_static').glob('trade_date=2026-10-29/**/rows.jsonl.gz'))
        path = paths[0] if paths else None
    if not path:
        return {}
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        return {r['symbol']: r.get('name') for r in map(json.loads, stream) if r.get('symbol')}


def _live_names(reader, cutoff, stock_static_path=None):
    fallback = {k: v for k, v in _read_names(stock_static_path).items() if v}
    read = getattr(reader, 'read_stock_static', None)
    if callable(read):
        try:
            snap = read(cutoff, False)
            source = 'td_stock_static_as_of'
            if not snap or not snap.get('rows'):
                snap = read(None, True)
                source = 'td_stock_static_latest'
            if snap and snap.get('rows'):
                names = {}
                for row in snap['rows']:
                    symbol = str(row.get('symbol') or '')
                    name = str(row.get('name') or '').strip()
                    if symbol and name:
                        if row.get('is_st') is True and 'ST' not in name.upper():
                            name = 'ST' + name
                        names[symbol] = name
                return {**fallback, **names}, source
        except Exception:
            pass
    return fallback, 'static_fallback_may_be_retrospective'


def _members(snapshot):
    from collections import defaultdict
    members, names = defaultdict(set), defaultdict(set)
    for row in (snapshot or {}).get('rows', []):
        symbol = str(row.get('symbol') or '')
        label = str(row.get('plate_member_label') or row.get('plate_name') or '').replace('、', ',').split(',')[0].strip()
        if symbol and label:
            members[label].add(symbol)
        name = row.get('stock_name') or row.get('symbol_name')
        if symbol and name:
            names[symbol].add(str(name))
    return members, {s: next(iter(v)) for s, v in names.items() if len(v) == 1}


def _solo_candidates(registry, members, names, today, previous, opening, artifact):
    from math import isfinite
    from statistics import mean
    valid = lambda x: isinstance(x, (int, float)) and isfinite(x)
    def ret(t):
        px, pc = t.get('px_milli'), t.get('pc_milli')
        return 100 * (px / pc - 1) if valid(px) and valid(pc) and px > 0 and pc > 0 else None
    if len(previous) != 5 or not registry:
        return []
    ranked = []
    for row in registry.get('rows', []):
        name = row.get('name')
        symbols = members.get(name, ())
        if row.get('class') not in ('THEME', 'NICHE') or not symbols:
            continue
        amounts = [[v for s in symbols if valid(v := ticks.get(s, {}).get('amt_yuan')) and v >= 0]
                   for ticks in [today, *previous]]
        minimum = min(len(symbols), max(3, int(len(symbols) * 0.6)))
        if any(len(values) < minimum for values in amounts):
            continue
        totals = [sum(values) for values in amounts]
        returns = [ret(today.get(s, {})) for s in symbols]
        returns = [v for v in returns if v is not None]
        baseline = mean(totals[1:])
        if baseline > 0 and returns and totals[0] / baseline >= 3 and mean(returns) > 0:
            ranked.append((totals[0] / baseline, name, symbols))
    ranked.sort(key=lambda r: (-r[0], r[1]))
    result, seen = [], set()
    for multiple, name, symbols in ranked[:2]:
        for symbol in sorted(symbols):
            if symbol in seen:
                continue
            seen.add(symbol)
            t35 = opening.get(symbol, {})
            r25, r35 = ret(today.get(symbol, {})), ret(t35)
            ap = t35.get('ap1_milli')
            active = (artifact or {}).get('active_monitoring_symbols')
            result.append({'symbol': symbol, 'name': names.get(symbol), 'theme': name,
                'crowding_multiple': multiple, 'ret_25': r25, 'ret_35': r35,
                'lift_35': r35 - r25 if r35 is not None and r25 is not None else None,
                'ask1_35': ap / 1000 if valid(ap) else None, 'av1_35': t35.get('av1'),
                'in_key_monitoring': symbol in active if isinstance(active, list) else None,
                'high_board_crowd_alert': (artifact or {}).get('high_board_crowd_alert')})
    return result


def _solo_reference(reader, cutoff):
    import taos
    from engine_core.data_pipeline.reference_snapshot_td import ReferenceSnapshotStore
    with ReferenceSnapshotStore(connect=lambda: taos.connect(**reader.connect_options)) as store:
        registry = store.read_as_of('plate_registry', cutoff)
        pm = store.read_as_of('plate_members', cutoff)
    from collections import defaultdict
    plate_names = {str(row.get('code') or row.get('plate_code')): row.get('name')
                   for row in (registry or {}).get('rows', [])
                   if (row.get('code') or row.get('plate_code')) and row.get('name')}
    members = defaultdict(set)
    for row in (pm or {}).get('rows', []):
        name, symbol = plate_names.get(str(row.get('plate_code') or '')), row.get('symbol')
        if name and symbol:
            members[name].add(str(symbol))
    _, names = _members(pm)
    return registry, members, names


def _solo_anchor_members(reader, registry, members, dates):
    import json
    import re
    from collections import defaultdict

    if not dates:
        return members
    window = dates[-20:]
    plate_names = {str(row.get('code') or row.get('plate_code')): row.get('name')
                   for row in (registry or {}).get('rows', [])
                   if (row.get('code') or row.get('plate_code')) and row.get('name')}
    history = defaultdict(set)
    for row in reader.read('limit_up_detail', window[0], window[-1]):
        if str(row.get('trade_date') or '')[:10] not in window:
            continue
        symbol = str(row.get('symbol') or '')
        if not symbol:
            continue
        try:
            codes = json.loads(row.get('reason_zscodes_json') or '[]')
        except (TypeError, ValueError):
            codes = []
        if not isinstance(codes, list):
            codes = []
        for code in [*codes, row.get('main_reason_plate_code')]:
            name = plate_names.get(str(code))
            if name:
                history[symbol].add(name)
        history[symbol].update(name.strip() for name in re.split(r'[、,+]', str(row.get('reason_plates_text') or '')) if name.strip())
    return {name: {symbol for symbol in symbols if not history.get(symbol) or name in history[symbol]}
            for name, symbols in members.items()}


def _cohorts(cache, previous, cutoff=None):
    from datetime import datetime
    from engine_core.sentiment_review.adapters.kaipan_cache import parse_historical_cohorts
    records = [r for r in cache if r.get('trade_date') == previous and r.get('his_bans') is not None]
    if cutoff:
        def available(r):
            try:
                return datetime.fromisoformat(r['available_at']) <= datetime.fromisoformat(cutoff)
            except (KeyError, TypeError, ValueError):
                return False
        records = [r for r in records if available(r)]
    return parse_historical_cohorts(records[-1]) if records else {}


def _ticks(reader, day, cut):
    rows = {}
    for row in reader.read_ticks(day, cut):
        symbol, stamp = str(row.get('symbol') or ''), str(row.get('ts') or '')
        if not symbol or stamp[:10] != day or stamp[11:19] > cut:
            continue
        if symbol in rows:
            raise ValueError(f'duplicate tick: {day} {symbol}')
        rows[symbol] = row
    return rows


def _fill_missing_orderbook(rows):
    """Fill empty intraday books only when trades and price limits are known."""
    result = {}
    for symbol, source in rows.items():
        row = dict(source)
        result[symbol] = row
        if any((row.get(key) or 0) > 0 for key in ('ap1_milli', 'bp1_milli', 'av1', 'bv1')):
            continue
        px, pc, amount, volume = (row.get(key) or 0 for key in ('px_milli', 'pc_milli', 'amt_yuan', 'vol_units'))
        if min(px, pc, amount, volume) <= 0:
            continue
        if symbol.startswith(('300', '301', '688', '689')):
            rate = 20
        elif symbol.startswith(('00', '60')):
            rate = 10
        else:
            continue
        # Prices are milli-yuan; exchange limits round half up to whole fen.
        up = ((pc * (100 + rate) + 500) // 1000) * 10
        down = ((pc * (100 - rate) + 500) // 1000) * 10
        if px < up - 15:
            row['ap1_milli'], row['av1'] = px, max(1, int(volume))
        if px > down + 15:
            row['bp1_milli'], row['bv1'] = px, max(1, int(volume))
    return result



def _backtest_quotes(rows):
    result = {}
    for symbol, source in rows.items():
        row = dict(source)
        price = row.get('px_milli')
        if price is None and row.get('px') is not None:
            price = row['px'] * 1000
        for side in ('ap', 'bp'):
            if row.get(side + '1_milli') is None and row.get(side + '1') is None:
                row[side + '1_milli'] = price
        for side in ('av1', 'bv1'):
            if row.get(side) is None:
                row[side] = row.get('vol_units') if row.get('vol_units') is not None else 100
        result[symbol] = row
    return result


def _cached_backtest_ticks(cache_dir, day, cut):
    from pathlib import Path
    targets = {'09:25:00': '092505', '09:25:05': '092505',
               '09:30:00': '093000', '09:30:05': '093000',
               '09:31:00': '093100', '09:31:30': '093100',
               '09:32:00': '093200', '09:32:05': '093200',
               '09:35:00': '093500', '09:45:00': '094530', '09:45:30': '094530'}
    if cut not in targets:
        raise ValueError(f'unsupported backtest cache cutoff: {cut}')
    path = Path(cache_dir) / (day + '_' + targets[cut] + '.pkl.gz')
    if not path.is_file():
        raise FileNotFoundError(f'backtest cache slice missing: {path}')
    with gzip.open(path, 'rb') as stream:
        records = pickle.load(stream)
    rows = {}
    for row in records:
        symbol, stamp = str(row.get('symbol') or ''), str(row.get('ts') or '')
        if symbol and stamp[:10] == day:
            if symbol in rows:
                raise ValueError(f'duplicate tick: {day} {symbol}')
            rows[symbol] = row
    return _backtest_quotes(rows)

def _candidates(members, names, ticks25, ticks45, cohorts, themes):
    from engine_core.sentiment_review.adapters.real_loader import _tick
    from engine_core.sentiment_review.factors._common import pct
    streaks, broken = cohorts.get('official_streaks'), cohorts.get('official_broken_symbols')
    candidates = []
    covered = set().union(*members.values()) if members else set()
    universe = set(ticks25) | set(ticks45)
    members = {**members, None: {s for s in universe - covered if s.startswith(('00', '60', '300', '301'))}}
    for theme, symbols in members.items():
        for symbol in sorted(symbols):
            row = ticks45.get(symbol, {})
            p, hi, lo = row.get('px_milli'), row.get('h_milli'), row.get('l_milli')
            pos = (p-lo)/(hi-lo) if all(isinstance(x, (int, float)) and x > 0 for x in (p, hi, lo)) and hi > lo else None
            def valid_pct(tick):
                px, pc = tick.get('px_milli'), tick.get('pc_milli')
                return pct(_tick(tick)) if px is not None and pc is not None and px > 0 and pc > 0 else None
            candidates.append(dict(symbol=symbol, name=names.get(symbol), theme=theme,
                ret_25=valid_pct(ticks25.get(symbol, {})), ret_45=valid_pct(row),
                intraday_pos_45=pos, amt_45_yuan=row.get('amt_yuan'),
                ask1=row['ap1_milli']/1000 if row.get('ap1_milli') is not None else None,
                av1=row.get('av1'), prev_streak=streaks.get(symbol, 0) if streaks is not None and (cohorts.get('streak_valid') is None or symbol in cohorts['streak_valid']) else None,
                prev_broken=int(symbol in broken) if broken is not None and (cohorts.get('broken_valid') is None or symbol in cohorts['broken_valid']) else None))
    return candidates



def _attach_market_history_tags(auction, artifact):
    active = (artifact or {}).get('active_monitoring_symbols')
    tags = (artifact or {}).get('dt_seat_tags') or {}
    for candidate in auction:
        symbol = candidate['symbol']
        candidate['in_key_monitoring'] = symbol in active if isinstance(active, list) else None
        tag = tags.get(symbol, {})
        candidate.update(tag)
        candidate['dt_net_buy_ratio'] = tag.get('net_buy_ratio')


def _ice_fields(candidates, bars, dates, quotes, artifact=None):
    from math import isfinite
    def number(x):
        return isinstance(x, (int, float)) and isfinite(x)
    monitored = artifact.get('active_monitoring_symbols') if artifact else None
    for c in candidates:
        symbol = c['symbol']
        bar = bars[dates[-1]].get(symbol, {})
        volumes = [bars[d].get(symbol, {}).get('volume_shares') for d in dates[-6:-1]]
        volume = bar.get('volume_shares')
        c['vol_ratio_5d'] = (volume / (sum(volumes) / 5) if len(volumes) == 5 and number(volume) and volume >= 0
                              and all(number(v) and v >= 0 for v in volumes) and sum(volumes) > 0 else None)
        c['prev_amt_yuan'] = bar.get('amount_yuan')
        c['in_key_monitoring'] = symbol in monitored if isinstance(monitored, list) else None
        q = quotes.get(symbol, {})
        px, pc, ap = q.get('px_milli'), q.get('pc_milli'), q.get('ap1_milli')
        c['ice_ret_45'] = 100 * (px / pc - 1) if number(px) and number(pc) and px > 0 and pc > 0 else None
        c['ice_ask1'] = ap / 1000 if number(ap) else None
        c['ice_av1'] = q.get('av1')


def _bars(reader, start, end):
    from collections import defaultdict
    result = defaultdict(dict)
    for row in reader.read('daily_kline', start, end):
        day, symbol = str(row.get('ts') or row.get('trade_date'))[:10], str(row.get('symbol') or '')
        if symbol in result[day]:
            raise ValueError(f'duplicate daily bar: {day} {symbol}')
        if symbol:
            result[day][symbol] = row
    return result


def _kline_cohorts(bars, dates):
    from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

    def limit(row, symbol):
        band = '0.20' if symbol.startswith(('300', '301')) else '0.10' if symbol.startswith(('00', '60')) else None
        try:
            pre = Decimal(str(row.get('pre_close')))
            if band is None or not pre.is_finite() or pre <= 0:
                return None
            return float((pre * (1 + Decimal(band))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
        except (InvalidOperation, TypeError, ValueError):
            return None

    def value(row, key):
        try:
            n = float(row[key])
            return n if __import__('math').isfinite(n) and n > 0 else None
        except (KeyError, TypeError, ValueError):
            return None

    streaks, broken, streak_valid, broken_valid = {}, set(), set(), set()
    window = dates[-15:]
    for symbol, row in bars[window[-1]].items():
        px, close, high = limit(row, symbol), value(row, 'close'), value(row, 'high')
        if px is None or close is None:
            continue
        if high is not None:
            broken_valid.add(symbol)
            if high >= px - 1e-6 and close < px - 1e-6:
                broken.add(symbol)
        count = 0
        for day in reversed(window):
            bar = bars[day].get(symbol, {})
            threshold, price = limit(bar, symbol), value(bar, 'close')
            if threshold is None or price is None:
                break
            if price < threshold - 1e-6:
                streak_valid.add(symbol)
                break
            count += 1
        else:
            streak_valid.add(symbol)
        if symbol in streak_valid:
            streaks[symbol] = count
    return {'official_streaks': streaks, 'official_broken_symbols': broken,
            'streak_valid': streak_valid, 'broken_valid': broken_valid}


def load_backtest_snapshots(dataset_path, td_config, kaipan_cache_dir, stock_static_path=None, cache_dir=None):
    """Load RETROSPECTIVE_BACKFILL inputs; this does not establish live availability."""
    from datetime import date, timedelta
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    from engine_core.sentiment_review.adapters.kaipan_cache import load_kaipan_cache
    data = load_dataset(dataset_path)
    days = sorted((d for d in data['intraday'] if any(p['time'] == '09:45' for p in d['timepoints'])), key=lambda d: d['trade_date'])
    if not days:
        raise ValueError('no 09:45 dataset records')
    reader, cache = TDReader(config=td_config), load_kaipan_cache(kaipan_cache_dir)
    first, last = days[0]['trade_date'], days[-1]['trade_date']
    end = (date.fromisoformat(last) + timedelta(days=7)).isoformat()
    bars = _bars(reader, (date.fromisoformat(first) - timedelta(days=90)).isoformat(), end)
    dates = sorted(bars)
    later = [d for d in dates if d > last]
    if not later:
        raise ValueError('missing next trading day for settlement')
    members, member_names = _members(reader.read_members(None, True))
    names = {**member_names, **{k: v for k, v in _read_names(stock_static_path).items() if v}}
    from statistics import median
    from .regime import compute_macro_b1_series
    from .resonance import build_resonance_candidates
    macro = {r['trade_date']: r for r in compute_macro_b1_series(bars)}
    def ticks(day, cut):
        if cache_dir is not None:
            return _cached_backtest_ticks(cache_dir, day, cut)
        return _backtest_quotes(_ticks(reader, day, cut))
    snapshots = []
    for day in days:
        d = day['trade_date']
        prior = [x for x in dates if x < d]
        if not prior: raise ValueError(f'missing prior daily bars for {d}')
        prev = prior[-1]
        p = next(p for p in day['timepoints'] if p['time'] == '09:45')
        t25, t45 = ticks(d, AUCTION_TICK_CUTOFF), ticks(d, '09:45:30')
        t3005, t3130 = ticks(d, '09:30:05'), ticks(d, '09:31:30')
        t32, t3205 = ticks(d, '09:32:00'), ticks(d, '09:32:05')
        t4500, prev_t25 = _ticks_after(reader, d, T4500_TICK_CUTOFF, '09:43:59'), ticks(prev, AUCTION_TICK_CUTOFF)
        if not t25 or not t45 or not bars.get(d): raise ValueError(f'missing quotes or close for {d}')
        themes = [dict(r) for r in p['factors']['auction_themes_5d']['features'] if r.get('n', 0) >= 5 and r.get('p45') is not None]
        prior_macro = macro.get(prev, {})
        raw = raw_from_point(p)
        raw.update(macro_state=prior_macro.get('macro_state'), macro_as_of=prev if prior_macro else None,
                   macro_above_ma20_pct=prior_macro.get('above_ma20_pct'), macro_idx=prior_macro.get('mkt_ew_idx'),
                   macro_ma20=prior_macro.get('mkt_ma20'), prev_eod_temp=prior_macro.get('eod_temp'))
        candidates = _candidates(members, names, t25, t45, _cohorts(cache, prev), themes)
        auction = _auction_candidates(bars, prior, names, t25, t32, t3005, t3205, prev_t25)
        from math import isfinite
        def position(symbol):
            window = [bars[date].get(symbol, {}) for date in prior[-20:]]
            highs, lows = [r.get('high') for r in window], [r.get('low') for r in window]
            close = bars[prev].get(symbol, {}).get('close')
            valid = lambda x: isinstance(x, (int, float)) and isfinite(x) and x > 0
            if len(window) == 20 and valid(close) and all(valid(x) for x in highs + lows) and max(highs) > min(lows):
                return 100 * (close - min(lows)) / (max(highs) - min(lows))
            return None
        positions = {c['symbol']: position(c['symbol']) for c in candidates}
        for candidate in candidates:
            candidate['pos20_prev'] = positions.get(candidate['symbol'])
        _ice_fields(candidates, bars, prior, t4500)
        for theme in themes:
            group = [c for c in candidates if c['theme'] == theme.get('theme')]
            values = [c['pos20_prev'] for c in group if c['pos20_prev'] is not None]
            returns = [c['ret_45'] for c in group if c['ret_45'] is not None]
            theme['pos20_prev'] = median(values) if values else None
            theme['up45'] = 100 * sum(x > 0 for x in returns) / len(returns) if returns else None
            theme['members'] = len(members.get(theme.get('theme'), ()))
        resonance = build_resonance_candidates(bars, prior, [r for r in cache if r.get('trade_date') and r['trade_date'] in prior],
                                               {c['symbol']: c for c in auction}, include_theme_followers=True)
        snapshots.append(MarketSnapshot(d, prev, d+'T09:45:30+08:00', raw, themes, candidates, t45,
            {s: r.get('close') for s, r in bars[d].items()}, quotes_093005=t3005, quotes_093130=t3130,
            quotes_093205=t3205, quotes_094500=t4500, auction_candidates=auction, resonance_candidates=resonance))
    d = later[0]
    snapshots.append(MarketSnapshot(d, last, d+'T09:45:30+08:00', {}, [], [], ticks(d, '09:45:30'),
        {s: r.get('close') for s, r in bars[d].items()}))
    if not snapshots[-1].quotes_0945: raise ValueError('missing settlement quotes')
    return snapshots



def _auction_candidates(bars, dates, names, t25, t32, t3005, t3205, prev_t25, include_theme_universe=False):
    from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
    from math import isfinite

    def number(x):
        return isinstance(x, (int, float)) and isfinite(x)

    def percent(t):
        px, pc = t.get('px_milli'), t.get('pc_milli')
        return 100 * (px / pc - 1) if number(px) and number(pc) and px > 0 and pc > 0 else None

    amounts = sorted((r['amt_yuan'] for symbol, r in prev_t25.items()
                      if symbol.startswith(('00', '60', '300', '301')) and number(r.get('amt_yuan'))), reverse=True)
    ranks = {}
    for index, amount in enumerate(amounts, 1):
        ranks.setdefault(amount, index)
    result = []
    for symbol, tick in sorted(t25.items()):
        if not symbol.startswith(('00', '60', '300', '301')) and not (include_theme_universe and symbol.startswith(('302', '688', '689'))):
            continue
        bar = bars[dates[-1]].get(symbol, {})
        close, pre = bar.get('close'), bar.get('pre_close')
        prev_pct = 100 * (close / pre - 1) if number(close) and number(pre) and close > 0 and pre > 0 else None
        is_lu = None
        if prev_pct is not None:
            try:
                band = Decimal('1.20') if symbol.startswith(('300', '301', '302', '688', '689')) else Decimal('1.10')
                limit = (Decimal(str(pre)) * band).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
                is_lu = Decimal(str(close)) >= limit
            except InvalidOperation:
                pass
        window = [bars[d].get(symbol, {}) for d in dates[-20:]]
        highs, lows = [r.get('high') for r in window], [r.get('low') for r in window]
        high, opening = bar.get('high'), bar.get('open')
        shadow = ((high - max(opening, close)) / pre if all(number(x) and x > 0 for x in (high, opening, close, pre)) else None)
        platform = max(highs[:-1]) if len(window) == 20 and all(number(x) and x > 0 for x in highs[:-1]) else None
        px = tick.get('px_milli')
        auction_price = px / 1000 if number(px) and px > 0 else None
        breakout = (auction_price >= high and auction_price >= platform * .985
                    if auction_price is not None and number(high) and high > 0 and platform is not None else None)
        pos = (100 * (close - min(lows)) / (max(highs) - min(lows))
               if len(window) == 20 and number(close) and all(number(x) for x in highs+lows) and max(highs) > min(lows) else None)
        q3005, q3205 = t3005.get(symbol, {}), t3205.get(symbol, {})
        ap3005, ap3205 = q3005.get('ap1_milli'), q3205.get('ap1_milli')
        amount = prev_t25.get(symbol, {}).get('amt_yuan')
        result.append({'symbol': symbol, 'name': names.get(symbol), 'pos20_prev': pos,
                       'prev_upper_shadow': shadow, 'platform_high': platform, 'is_breakout': breakout,
                       'prev_amt_yuan': bar.get('amount_yuan'), 'price25': auction_price,
                       'prev_pct_chg': prev_pct, 'prev_is_lu': is_lu, 'amt25_yuan': tick.get('amt_yuan'), 'prev_amt25_yuan': amount,
                       'p25': percent(tick), 'p32': percent(t32.get(symbol, {})),
                       'prev_auc_rank': ranks.get(amount) if number(amount) else None,
                       'ask1_3005': ap3005 / 1000 if number(ap3005) else None, 'av1_3005': q3005.get('av1'),
                       'ask1_3205': ap3205 / 1000 if number(ap3205) else None, 'av1_3205': q3205.get('av1')})
    return result


_THEME_AUCTION_NAMES = {'theme_peer_relay_0925', 'theme_funnel_1b2b_0925'}
_RESONANCE_NAMES = {'sym_3b_res_auc_pos', 'sym_succ_auc_pos', 'sym_vol_clean_res', 'solo_shd_break_pos'}


def _theme_auction_features(candidates, members, themes, t25, t20, streaks, ladder):
    from collections import defaultdict
    from math import isfinite
    from engine_core.auction_theme_buckets import normalize_theme_label
    from engine_core.auction_theme_cards import non_theme_reason

    valid = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and isfinite(x)
    labels = {}
    for row in (members or {}).get('rows', []):
        symbol = str(row.get('symbol') or '')
        if not symbol or symbol in labels:
            continue
        for raw in str(row.get('plate_member_label') or '').replace('、', ',').split(','):
            label = normalize_theme_label(raw)
            if label and not non_theme_reason(label, extended=True):
                labels[symbol] = label
                break
    buckets = defaultdict(list)
    for symbol, tick in t25.items():
        px = tick.get('px_milli')
        if symbol in labels and valid(px) and px > 0:
            buckets[labels[symbol]].append(symbol)
    top = {name: (row.get('rank'), row.get('crowding_multiple')) for name, row in themes.items()}
    counts = defaultdict(int)
    complete_ladder = ladder is not None and all(row.get('streak_n') is not None for row in ladder)
    if complete_ladder:
        for row in ladder:
            if row.get('streak_n') == 1 and (label := labels.get(str(row.get('symbol') or ''))) in top:
                counts[label] += 1
    for c in candidates:
        symbol = c['symbol']
        tick = t25.get(symbol, {})
        px, pc, px20 = tick.get('px_milli'), (None if tick.get('_pc_from_daily') else tick.get('pc_milli')), t20.get(symbol, {}).get('px_milli')
        label = labels.get(symbol)
        c.update(in_top10_theme=label in top, theme_label=None, theme_rank=None,
                 theme_crowding_multiple=None, theme_t1_1b_cnt=None, theme_loo_up_ratio=None,
                 late_auc_lift=px / px20 - 1 if valid(px) and valid(px20) and px > 0 and px20 > 0 else None,
                 pos20=c['pos20_prev'] / 100 if valid(c.get('pos20_prev')) else None,
                 open_gap=px / pc - 1 if valid(px) and valid(pc) and px > 0 and pc > 0 else None,
                 streak=streaks.get(symbol))
        if label not in top:
            continue
        rank, multiple = top[label]
        symbols = buckets[label]
        changes = []
        for peer in symbols:
            if peer == symbol:
                continue
            q = t25[peer]; p, prev = q.get('px_milli'), (None if q.get('_pc_from_daily') else q.get('pc_milli'))
            if valid(p) and valid(prev) and p > 0 and prev > 0:
                changes.append(p > prev)
        c.update(theme_label=label, theme_rank=rank, theme_crowding_multiple=multiple,
                 theme_t1_1b_cnt=counts[label] if complete_ladder else None,
                 theme_loo_up_ratio=sum(changes) / len(changes) if len(changes) >= 3 else None)


def _read_partition(root, dataset, day, cutoff=None):
    import gzip
    from datetime import datetime
    import json
    from pathlib import Path

    versions = []
    for manifest in (Path(root) / dataset / ('trade_date=' + day)).glob('*/*/manifest.json'):
        try:
            metadata = json.loads(manifest.read_text(encoding='utf-8'))
            available = metadata.get('available_at') or ''
            instant = datetime.fromisoformat(available.replace('Z', '+00:00'))
            if instant.tzinfo is None or (cutoff and instant > datetime.fromisoformat(cutoff)):
                continue
            versions.append((instant, str(manifest), manifest.parent / 'rows.jsonl.gz'))
        except (OSError, ValueError, TypeError):
            continue
    if not versions:
        return None
    try:
        with gzip.open(max(versions)[2], 'rt', encoding='utf-8') as handle:
            return [json.loads(line) for line in handle if line.strip()]
    except (OSError, ValueError, TypeError):
        return None


def _read_theme_panorama(root, trade_date):
    import json
    rows = _read_partition(root, 'auction_panorama', trade_date, trade_date + 'T09:29:00+08:00')
    try:
        product = json.loads(next(row['product_json'] for row in rows or [] if row.get('row_kind') == 'product'))
        themes = product['theme_buckets']['curated_themes']
        return {row['name']: row for row in themes if row.get('name')}
    except (StopIteration, KeyError, TypeError, ValueError):
        return {}


def _read_ladder_partition(root, trade_date):
    return _read_partition(root, 'ladder_daily', trade_date)


def _attach_theme_auction_features(reader, trade_date, bars, dates, candidates, t25):
    import os
    from engine_core.data_pipeline.reference_snapshot_td import ReferenceSnapshotStore
    import taos
    cutoff = trade_date + 'T09:25:00+08:00'
    try:
        with ReferenceSnapshotStore(connect=lambda: taos.connect(**reader.connect_options)) as store:
            members = store.read_as_of('plate_members', cutoff)
    except Exception:
        members = None
    root = os.getenv('CORE_DATA_ROOT', '/home/exedev/core-data')
    themes = _read_theme_panorama(root, trade_date)
    ladder = _read_ladder_partition(root, dates[-1]) if dates else None
    t20 = _ticks(reader, trade_date, '09:20:00')
    streaks = _kline_cohorts(bars, dates)['official_streaks']
    fallback_symbols = getattr(reader, '_pc_fallback_symbols', {}).get((trade_date, '09:25:00'), set())
    safe_t25 = {symbol: dict(tick, _pc_from_daily=True) if symbol in fallback_symbols else tick
                for symbol, tick in t25.items()}
    _theme_auction_features(candidates, members, themes, safe_t25, t20, streaks, ladder)


def _ticks_after(reader, day, cut, lower):
    rows = _ticks(reader, day, cut)
    # Compare full time strings so sub-second ticks after the boundary remain eligible.
    return {s: r for s, r in rows.items() if str(r.get('ts'))[11:] > lower}


def _ensure_live_0945_ready(trade_date, t45, t4500, needs, t4545=None):
    import re
    times = [stamp for row in t45.values()
             if re.fullmatch(r'\d{2}:\d{2}:\d{2}', stamp := str(row.get('ts') or '')[11:19])]
    if times and max(times) < '09:45:00':
        raise RuntimeError(f'intraday_0945_ticks_not_ready: {trade_date} max_t45_ts={max(times)}')
    if 't4500' in needs and (not t4500 or (len(t45) >= 1000 and len(t4500) < 500)):
        raise RuntimeError(f'intraday_0945_ticks_not_ready: {trade_date} t4500_count={len(t4500 or {})} t45_count={len(t45)}')
    if 't4545' in needs and (not t4545 or (len(t45) >= 1000 and len(t4545) < 500)):
        raise RuntimeError(f'intraday_0945_ticks_not_ready: {trade_date} t4545_count={len(t4545 or {})} t45_count={len(t45)}')


def load_live_c6_preopen_inputs(trade_date, td_config, shadow_dir, stock_static_path=None):
    from datetime import date, timedelta
    from decimal import Decimal
    from math import isfinite
    from pathlib import Path
    from .engine import RegimeHistoryStore
    from .market_history import read_preopen_market_history_artifact

    day = date.fromisoformat(trade_date)
    history = RegimeHistoryStore(Path(shadow_dir) / 'macro_regime_history.jsonl').before(trade_date)
    last = history[-1] if history else {}
    temp = last.get('eod_temp')
    if not isinstance(temp, (int, float)) or isinstance(temp, bool) or not isfinite(temp):
        raise ValueError('missing prior eod_temp')
    result = {'prev_eod_temp': temp, 'prev_date': last['trade_date'], 'macro_as_of': last['trade_date'],
              'is_ice': temp <= 25.0, 'candidates': []}
    if not result['is_ice']:
        return result
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    reader = TDReader(config=td_config)
    bars = _bars(reader, (day - timedelta(days=90)).isoformat(), (day - timedelta(days=1)).isoformat())
    dates = sorted(d for d in bars if d < trade_date)
    if not dates:
        raise ValueError('missing prior daily bars')
    ticks = _ticks(reader, trade_date, '09:25:00')
    if not ticks:
        raise ValueError('missing 09:25 ticks')
    names, _ = _live_names(reader, f'{trade_date}T09:25:00+08:00', stock_static_path)
    rows = _auction_candidates(bars, dates, names, ticks, {}, {}, {}, {})
    for row in rows:
        bar = bars[dates[-1]].get(row['symbol'], {})
        if row['prev_pct_chg'] is not None:
            row['prev_pct_chg'] = float((Decimal(str(bar['close'])) / Decimal(str(bar['pre_close'])) - 1) * 100)
        px = ticks[row['symbol']].get('px_milli')
        row['price25'] = px / 1000 if isinstance(px, (int, float)) and isfinite(px) and px > 0 else None
    artifact = read_preopen_market_history_artifact(shadow_dir, trade_date)
    monitored = set((artifact or {}).get('active_monitoring_symbols') or ())
    result['candidates'] = sorted((r for r in rows
        if r['symbol'] not in monitored and r['symbol'].startswith(('300', '301')) and r.get('name')
        and 'ST' not in r['name'].upper() and '退' not in r['name']
        and r['prev_is_lu'] is False and r['prev_pct_chg'] is not None and r['prev_pct_chg'] <= -5.0
        and isinstance(r['amt25_yuan'], (int, float)) and isfinite(r['amt25_yuan']) and r['amt25_yuan'] >= 10_000_000
        and r['pos20_prev'] is not None), key=lambda r: (r['pos20_prev'], r['symbol']))[:5]
    return result


def _regulatory_names(artifact, names):
    artifact = artifact or {}
    keys = ('sev_pos_trigger_symbols', 'active_monitoring_symbols', 'newly_monitored_symbols', 'near_severe_symbols')
    symbols = {s for key in keys for s in (artifact.get(key) or [])}
    return {'symbol_names': {s: names.get(s, '') for s in symbols},
            **{key: artifact.get(key) or [] for key in keys}}


def _spec_meta(spec, catalog):
    from types import SimpleNamespace
    fallback = catalog.get(spec.name)
    fields = ('data_needs', 'mail_slots', 'uses_ice_gate', 'uses_sector_funnel')
    return SimpleNamespace(**{name: getattr(spec, name, getattr(fallback, name, () if name in ('data_needs', 'mail_slots') else False)) for name in fields})


def _collect_data_needs(specs, catalog):
    return set().union(*(getattr(_spec_meta(spec, catalog), 'data_needs', ()) for spec in specs))


def load_live_auction_preopen_inputs(trade_date, td_config, shadow_dir, stock_static_path=None):
    import json
    from datetime import date, timedelta
    from math import isfinite
    from pathlib import Path
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    from .engine import RegimeHistoryStore, resolve_strategy_specs, spec_by_name, load_strategies_config, resolve_unified_config, is_strategy_email_enabled
    from .unified_portfolio import DT, UNIFIED_PORTFOLIO_NAME
    from .market_history import read_preopen_market_history_artifact
    from .resonance import build_resonance_candidates

    day = date.fromisoformat(trade_date)
    root = Path(shadow_dir)
    history = RegimeHistoryStore(root / 'macro_regime_history.jsonl').before(trade_date)
    last = history[-1] if history else {}
    temp = last.get('eod_temp')
    cfg = load_strategies_config(root / 'strategies.json')
    specs = resolve_strategy_specs(root / 'strategies.json')
    catalog = spec_by_name()
    enabled_names = {s.name for s in specs}
    preopen_specs = [s for s in specs if '0926' in getattr(_spec_meta(s, catalog), 'mail_slots', ())]
    email_specs = [s for s in preopen_specs if is_strategy_email_enabled(s.name, cfg, getattr(s, 'enabled', True))]
    unified_on, unified_cfg, active_pillars = resolve_unified_config(cfg, enabled_names)
    unified_mail_on = unified_on and bool(active_pillars) and is_strategy_email_enabled(UNIFIED_PORTFOLIO_NAME, cfg, False)
    unified_preopen_specs = [s for s in preopen_specs if s.name in active_pillars]
    unified_only_mail = bool(not email_specs and unified_mail_on and unified_preopen_specs)
    display_specs = email_specs if email_specs else (unified_preopen_specs if unified_only_mail else [])
    if not preopen_specs or not display_specs:
        artifact = read_preopen_market_history_artifact(shadow_dir, trade_date)
        names = _read_names(stock_static_path)
        return {'trade_date': trade_date, 'artifact': artifact, **(artifact or {}), **_regulatory_names(artifact, names),
                'prev_eod_temp': temp, 'prev_date': last.get('trade_date'), 'is_ice': isinstance(temp, (int, float)) and temp <= 25,
                'strategies': [], 'unified_only_mail': False, 'total_picks': 0, 'active_strategy_count': len(preopen_specs), 'email_strategy_count': 0,
                'show_ice_gate': False, 'unified_preopen': {'enabled': False}, 'v1_enabled': 'v1_h3_cont_2m' in enabled_names}
    needs = _collect_data_needs(preopen_specs, catalog)
    if not isinstance(temp, (int, float)) or isinstance(temp, bool) or not isfinite(temp):
        raise ValueError('missing prior eod_temp')
    is_ice = temp <= 25.0
    reader = TDReader(config=td_config)
    bars = _bars(reader, (day - timedelta(days=90)).isoformat(), (day - timedelta(days=1)).isoformat())
    dates = sorted(d for d in bars if d < trade_date)
    if not dates:
        raise ValueError('missing prior daily bars')
    ticks = _ticks(reader, trade_date, AUCTION_TICK_CUTOFF)
    if not ticks:
        raise ValueError('missing 09:25 ticks')
    names, stock_names_source = _live_names(reader, f'{trade_date}T09:25:00+08:00', stock_static_path)
    theme_enabled = 'theme_auction' in needs
    prev_t25 = _ticks(reader, dates[-1], AUCTION_TICK_CUTOFF) if 'prev_t25' in needs else {}
    auction = _auction_candidates(bars, dates, names, ticks, {}, ticks, {}, prev_t25, theme_enabled)
    for row in auction:
        px = ticks.get(row['symbol'], {}).get('px_milli')
        row['price25'] = px / 1000 if isinstance(px, (int, float)) and isfinite(px) and px > 0 else None
    if theme_enabled:
        _attach_theme_auction_features(reader, trade_date, bars, dates, auction, ticks)
    artifact = read_preopen_market_history_artifact(shadow_dir, trade_date)
    _attach_market_history_tags(auction, artifact)
    if 'resonance' in needs:
        from engine_core.sentiment_review.adapters.kaipan_cache import load_kaipan_cache
        cache_dir = cfg.get('kaipan_cache_dir') if isinstance(cfg, dict) else None
        cache = load_kaipan_cache(cache_dir) if cache_dir else []
        resonance_cache, resonance_source = _resonance_cache(reader, cache, dates, trade_date)
        resonance = build_resonance_candidates(bars, dates, resonance_cache, {c['symbol']: c for c in auction}, include_theme_followers=True)
    else:
        resonance, resonance_source = [], 'disabled'
    regime_raw = {'prev_eod_temp': temp, 'macro_as_of': last.get('trade_date'), 'preopen_market_history': artifact}
    snapshot = MarketSnapshot(
        trade_date=trade_date,
        prior_trade_date=dates[-1],
        asof_ts=f'{trade_date}T{AUCTION_TICK_CUTOFF}+08:00',
        themes=(),
        candidates=(),
        quotes_0945={},
        regime_raw=regime_raw,
        source_metadata={'mode': 'auction_preopen', 'resonance_source': resonance_source, 'preopen_quote_proxy': AUCTION_TICK_CUTOFF, 'stock_names': stock_names_source},
        auction_candidates=tuple(auction),
        resonance_candidates=tuple(resonance),
        quotes_093005=ticks,
    )
    auction_by_sym = {c['symbol']: c for c in auction}
    strategies = []
    total_picks = 0
    for spec in preopen_specs:
        regime = spec.regime.detect(snapshot, [])
        if regime.target_exposure <= 0:
            strategies.append({'name': spec.name, 'unified_pillar': spec.name in active_pillars, 'email_enabled': is_strategy_email_enabled(spec.name, cfg, getattr(spec, 'enabled', True)), 'regime': regime.label, 'status': 'skipped', 'reason': ','.join(regime.reasons) or regime.label, 'picks': []})
            continue
        selection = spec.selector.select(snapshot)
        picks = []
        for pick in selection.picks:
            sym = pick[0]
            meta = auction_by_sym.get(sym, {})
            picks.append({
                'symbol': sym,
                'name': meta.get('name') or names.get(sym) or '未知',
                'price25': meta.get('price25') or (pick[2] if len(pick) > 2 else None),
                'p25': meta.get('p25'),
                'amt25_yuan': meta.get('amt25_yuan'),
                'tag': pick[3] if len(pick) > 3 else '',
            })
        total_picks += len(picks)
        strategies.append({
            'name': spec.name,
            'unified_pillar': spec.name in active_pillars,
            'email_enabled': is_strategy_email_enabled(spec.name, cfg, getattr(spec, 'enabled', True)),
            'regime': regime.label,
            'status': 'buy' if picks else 'empty',
            'reason': f'选出{len(picks)}只' if picks else '无符合条件标的',
            'picks': picks,
        })
    unified_mail_on = unified_on and bool(active_pillars) and is_strategy_email_enabled(UNIFIED_PORTFOLIO_NAME, cfg, False)
    unified_preopen = {'enabled': False}
    if unified_mail_on:
        cooled = False
        if DT in active_pillars and unified_cfg.dt_cooldown:
            state_path = root / (UNIFIED_PORTFOLIO_NAME + '.json')
            saved = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {}
            last_dt = (saved.get('portfolio_state') or {}).get('last_dt_signal_date')
            cooled = bool(last_dt and last_dt == dates[-1])
        unified_preopen = {'enabled': True, 'dt_cooled_today': cooled, 'active_pillars': active_pillars,
                           'morning_cap': unified_cfg.morning_cap, 'single_stock_cap': unified_cfg.single_stock_cap,
                           'b1_bear_green_cap': unified_cfg.b1_bear_green_cap, 'b1_bull_cap': unified_cfg.b1_bull_cap}
    return {
        'active_strategy_count': len(preopen_specs), 'email_strategy_count': len(display_specs), 'unified_only_mail': unified_only_mail,
        'show_ice_gate': any(getattr(_spec_meta(s, catalog), 'uses_ice_gate', False) for s in display_specs),
        'v1_enabled': 'v1_h3_cont_2m' in enabled_names,
        'unified_preopen': unified_preopen,
        **_regulatory_names(artifact, names),
        'trade_date': trade_date,
        'prev_eod_temp': temp,
        'prev_date': last.get('trade_date'),
        'is_ice': is_ice,
        'regulatory_regime': (artifact or {}).get('regulatory_regime', '未知'),
        'active_monitoring_count': (artifact or {}).get('active_monitoring_count', 0),
        'newly_monitored_symbols': (artifact or {}).get('newly_monitored_symbols') or [],
        'sev_pos_trigger_count': (artifact or {}).get('sev_pos_trigger_count'),
        'sev_pos_trigger_symbols': (artifact or {}).get('sev_pos_trigger_symbols') or [],
        'sev_pos_trigger_times': (artifact or {}).get('sev_pos_trigger_times') or {},
        'monitoring_windows': (artifact or {}).get('monitoring_windows') or {},
        'near_severe_rooms': (artifact or {}).get('near_severe_rooms') or {},
        'high_board_crowd_alert': (artifact or {}).get('high_board_crowd_alert'),
        'strategies': strategies,
        'total_picks': total_picks,
    }


def load_live_v1_open_inputs(trade_date, td_config, shadow_dir, stock_static_path=None):
    from datetime import date, timedelta
    from math import isfinite
    from pathlib import Path
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    from .engine import resolve_strategy_specs, load_strategies_config, is_strategy_email_enabled
    from .market_history import read_preopen_market_history_artifact

    day = date.fromisoformat(trade_date)
    root = Path(shadow_dir)
    specs = [s for s in resolve_strategy_specs(root / 'strategies.json') if s.name == 'v1_h3_cont_2m']
    cfg = load_strategies_config(root / 'strategies.json')
    if not specs or not is_strategy_email_enabled('v1_h3_cont_2m', cfg, True):
        artifact = read_preopen_market_history_artifact(shadow_dir, trade_date)
        names = _read_names(stock_static_path)
        return {'trade_date': trade_date, 'artifact': artifact, **(artifact or {}), **_regulatory_names(artifact, names),
                'enabled': bool(specs), 'v1_enabled': bool(specs), 'email_enabled': False, 'picks': [], 'total_picks': 0}
    reader = TDReader(config=td_config)
    bars = _bars(reader, (day - timedelta(days=90)).isoformat(), (day - timedelta(days=1)).isoformat())
    dates = sorted(d for d in bars if d < trade_date)
    if not dates:
        raise ValueError('missing prior daily bars')
    t25 = _ticks(reader, trade_date, AUCTION_TICK_CUTOFF)
    t32 = _ticks_after(reader, trade_date, '09:32:00', '09:30:00')
    t3205 = _ticks_after(reader, trade_date, '09:32:05', '09:32:00')
    prev_t25 = _ticks(reader, dates[-1], AUCTION_TICK_CUTOFF)
    if not t25 or not t32:
        raise ValueError('missing 09:25 or 09:32 ticks')
    names, _ = _live_names(reader, f'{trade_date}T09:32:05+08:00', stock_static_path)
    auction = _auction_candidates(bars, dates, names, t25, t32, {}, t3205, prev_t25)
    artifact = read_preopen_market_history_artifact(shadow_dir, trade_date)
    _attach_market_history_tags(auction, artifact)
    snapshot = MarketSnapshot(
        trade_date=trade_date,
        prior_trade_date=dates[-1],
        asof_ts=f'{trade_date}T09:32:05+08:00',
        themes=(),
        candidates=(),
        quotes_0945={},
        regime_raw={'preopen_market_history': artifact},
        source_metadata={'mode': 'v1_open'},
        auction_candidates=tuple(auction),
        quotes_093205=t3205,
    )
    specs = [s for s in resolve_strategy_specs(root / 'strategies.json') if s.name == 'v1_h3_cont_2m']
    alert_fields = {**_regulatory_names(artifact, names), 'high_board_crowd_alert': (artifact or {}).get('high_board_crowd_alert'),
                    'sev_pos_trigger_count': (artifact or {}).get('sev_pos_trigger_count'),
                    'sev_pos_trigger_times': (artifact or {}).get('sev_pos_trigger_times') or {},
                    'monitoring_windows': (artifact or {}).get('monitoring_windows') or {},
                    'active_monitoring_count': (artifact or {}).get('active_monitoring_count', 0),
                    'prev_date': (artifact or {}).get('prev_date'),
                    'near_severe_rooms': (artifact or {}).get('near_severe_rooms') or {}}
    if not specs:
        return {'trade_date': trade_date, 'enabled': False, 'v1_enabled': False, 'picks': [], 'total_picks': 0, **alert_fields}
    spec = specs[0]
    selection = spec.selector.select(snapshot)
    auction_by_sym = {c['symbol']: c for c in auction}
    picks = []
    for pick in selection.picks:
        sym = pick[0]
        meta = auction_by_sym.get(sym, {})
        px32 = t32.get(sym, {}).get('px_milli')
        price32 = (pick[2] if len(pick) > 2 and pick[2] else (px32 / 1000 if isinstance(px32, (int, float)) and isfinite(px32) and px32 > 0 else None))
        picks.append({
            'symbol': sym,
            'name': meta.get('name') or names.get(sym) or '未知',
            'price32': price32,
            'p25': meta.get('p25'),
            'p32': meta.get('p32'),
            'amt25_yuan': meta.get('amt25_yuan'),
            'tag': pick[3] if len(pick) > 3 else '竞价',
        })
    return {'trade_date': trade_date, 'enabled': True, 'v1_enabled': True, 'email_enabled': is_strategy_email_enabled('v1_h3_cont_2m', cfg, True), 'picks': picks, 'total_picks': len(picks), **alert_fields}

def _cache_available_by(records, cutoff):
    from datetime import datetime
    def available(record):
        try:
            return datetime.fromisoformat(record['available_at']) <= datetime.fromisoformat(cutoff)
        except (KeyError, TypeError, ValueError):
            return False
    return [record for record in records if available(record)]


def _resonance_cache(reader, cache, dates, trade_date):
    from datetime import datetime
    from engine_core.sentiment_review.adapters.kaipan_cache import parse_historical_cohorts

    cutoff = trade_date + 'T09:25:00+08:00'
    records = _cache_available_by(cache, cutoff)
    by_date = {r['trade_date']: r for r in records if r.get('trade_date') in dates
               and parse_historical_cohorts(r)['official_streaks'] is not None}
    grouped = {}
    for row in reader.read('limit_up_detail', dates[0], dates[-1]):
        day = str(row.get('trade_date') or '')[:10]
        if day not in dates or day > dates[-1] or day in by_date:
            continue
        timestamps = (row.get('available_at'), row.get('first_observed_at'))
        for available in (value for value in timestamps if value):
            try:
                if datetime.fromisoformat(str(available)) > datetime.fromisoformat(cutoff):
                    break
            except (TypeError, ValueError):
                break
        else:
            available = None
        if available:
            continue
        symbol = str(row.get('symbol') or '')
        try:
            streak = int(row.get('lb_days'))
        except (TypeError, ValueError, OverflowError):
            continue
        if len(symbol) != 6 or not symbol.isascii() or not symbol.isdigit() or streak < 1:
            continue
        values = [None] * 16
        values[0], values[1], values[5], values[15] = symbol, row.get('name'), row.get('theme') or row.get('reason_plates_text'), streak
        grouped.setdefault(day, {str(i): {'ok': True, 'data': {'info': [[]]}} for i in range(1, 6)})[str(min(streak, 5))]['data']['info'][0].append(values)
    for day, bans in grouped.items():
        by_date[day] = {'trade_date': day, 'available_at': None, 'his_bans': bans, 'source': 'td_limit_up_detail'}
    source = ('degraded_missing_limit_up' if len(dates) < 2 or any(d not in by_date for d in dates[-2:])
              else 'td_limit_up_detail' if grouped else 'kaipan_cache')
    return list(by_date.values()), source


def _load_hot_plate_frames(reader, day, required_labels=('t28', 't45'), next_day=None):
    import json
    from collections import defaultdict
    from datetime import date, timedelta
    from pathlib import Path
    date.fromisoformat(day)
    frames = []
    def add(key, rows):
        if isinstance(rows, list) and len(rows) >= 200 and all(
                isinstance(r, dict) and len(r.get('raw_fields') or ()) >= 13 for r in rows):
            frames.append((str(key), rows))
    try:
        from engine_core.sentiment_review.adapters.td_reader import _redis_cache_client
        client = _redis_cache_client()
        if client:
            for key in client.scan_iter(match=f'core:cache:data:hot_plates:{day}:*'):
                try:
                    obj = json.loads(client.get(key))
                    add(key.decode() if isinstance(key, bytes) else key, obj.get('rows') if isinstance(obj, dict) else obj)
                except (ValueError, TypeError, KeyError):
                    continue
    except Exception:
        pass
    next_day = next_day or (date.fromisoformat(day) + timedelta(days=7)).isoformat()
    def covered():
        try:
            for lbl in required_labels:
                _select_hot_plate_frame(frames, day, lbl, next_day)
            return True
        except ValueError:
            return False
    if not covered():
        try:
            import taos
            conn = taos.connect(**reader.connect_options)
            try:
                cur = conn.cursor()
                try:
                    cur.execute(f"SELECT version, available_at, chunk_no, chunk_count, payload FROM core_data.cold_hot_plates_archive WHERE trade_date = '{day}' AND chunk_no >= 0")
                    chunks = defaultdict(list)
                    for version, avail, number, count, payload in cur.fetchall():
                        chunks[(str(version), str(avail))].append((number, count, bytes(payload)))
                    for (version, _), parts in chunks.items():
                        parts.sort()
                        if parts and len(parts) == parts[0][1] and all(p[1] == len(parts) for p in parts) and [p[0] for p in parts] == list(range(len(parts))):
                            add(version, json.loads(b''.join(p[2] for p in parts))['rows'])
                finally:
                    cur.close()
            finally:
                conn.close()
        except Exception:
            pass
    if not frames:
        for path in sorted((Path('/home/exedev/core-data/hot_plates') / f'trade_date={day}').glob('**/rows.jsonl.gz')):
            with gzip.open(path, 'rt', encoding='utf-8') as stream:
                add(str(path), [json.loads(line) for line in stream if line.strip()])
    return frames


def _select_hot_plate_frame(frames, day, label, next_day=None):
    excluded = set('801351 801366 801522 801574 801740 801751 801306 801573 801572 801310 801743 801450 801033 801631 801530 801862 801856 801314 801082'.split())
    words = ('ST','增长','预增','亏损','次新','国有','专精','科创','破净','股息','中字头','昨日','百元','融资','融券','深股通','沪股通','MSCI','标普','富时','转债','基金','机构','同花顺')
    matches = []
    for key, rows in frames:
        avail = str(rows[0].get('available_at', ''))
        src = str(rows[0].get('source_max', rows[0].get('response_max', '')))
        tm = avail[11:19]
        if label == 'prev':
            ok = (src == '1500' or (avail[:10] == day and '15:00:00' <= tm <= '15:30:00')) and avail <= next_day + 'T09:00:00+08:00'
        else:
            lo, hi = {'t28': ('09:25:00', '09:29:00'), 't45': ('09:40:00', '09:45:40')}[label]
            ok = avail[:10] == day and src != '1500' and lo <= tm <= hi
        if ok:
            matches.append((avail, key, rows))
    if not matches:
        raise ValueError(f'missing_hot_plates_frame:{day}:{label}')
    _, _, rows = max(matches, key=lambda item: (item[0], item[1]))
    out = {}
    for row in rows:
        rf = row['raw_fields']
        code, name = str(rf[0]), str(rf[1])
        if code in out or code in excluded or any(w in name for w in words) or name.endswith(('省','市','区','板块')):
            continue
        out[code] = {'plate_code': code, 'plate_name': name, 'strength': float(rf[2]), 'chg': float(rf[3]), 'net_yi': float(rf[6]) / 1e8}
    for rank, fields in (('trank_str', ('strength', 'net_yi')), ('trank_chg', ('chg', 'net_yi')), ('trank_net', ('net_yi', 'strength'))):
        for i, row in enumerate(sorted(out.values(), key=lambda r: (-r[fields[0]], -r[fields[1]], r['plate_code'])), 1):
            row[rank] = i
    return out


def _build_egc45_inputs(reader, trade_date, bars, dates, member_snapshot, names, artifact):
    try:
        return _compute_egc45_inputs(reader, trade_date, bars, dates, member_snapshot, names, artifact)
    except Exception as exc:
        return (), {'status': f'DEGRADED:{type(exc).__name__}', 'detail': str(exc)[:160]}


def _compute_egc45_inputs(reader, trade_date, bars, dates, member_snapshot, names, artifact):
    from collections import defaultdict
    from statistics import mean, median
    prev = dates[-1] if dates else ''
    previous = _select_hot_plate_frame(_load_hot_plate_frames(reader, prev, ('prev',), trade_date), prev, 'prev', trade_date)
    frames = _load_hot_plate_frames(reader, trade_date, ('t28', 't45'))
    p28 = _select_hot_plate_frame(frames, trade_date, 't28')
    p45 = _select_hot_plate_frame(frames, trade_date, 't45')
    nets = sorted((float(row['net_yi']) for row in p45.values() if row.get('net_yi') is not None), reverse=True)
    hp_45_top5_net_yi = sum(nets[:5]) if nets else None
    ticks = _ticks(reader, trade_date, '09:45:00')
    chips = {str(r['symbol']): float(r['profit_ratio']) for r in reader.read('chip', prev, prev) if r.get('profit_ratio') is not None}
    if not chips:
        raise ValueError('missing_chip_indicators')
    if isinstance(artifact, dict) and isinstance(artifact.get('active_monitoring_symbols'), list):
        blocked = set(artifact['active_monitoring_symbols'])
    elif artifact is None:
        import taos
        conn = taos.connect(**reader.connect_options)
        try:
            cur = conn.cursor()
            try:
                cur.execute(f"SELECT symbol FROM stock_market_history_2026.key_monitoring_period_v1 WHERE first_request_date < '{trade_date}' AND period_start_date <= '{trade_date}' AND period_end_date >= '{trade_date}'")
                blocked = {str(r[0]).zfill(6) for r in cur.fetchall()}
            finally:
                cur.close()
        finally:
            conn.close()
    else:
        blocked = set()
    min_prior_bars = min(5, len(dates))
    bar_counts = defaultdict(int)
    for day in dates:
        for symbol in bars[day]:
            bar_counts[symbol] += 1
    def valid(s):
        name = str(names.get(s) or '')
        return (not s.startswith(('8', '4', '92')) and 'ST' not in name.upper() and '退' not in name
                and not name.strip().upper().startswith(('N', 'C'))
                and min_prior_bars > 0 and bar_counts.get(s, 0) >= min_prior_bars)
    yhot_top3_45 = None
    yhot_top3 = None
    try:
        import taos
        conn = taos.connect(**reader.connect_options)
        try:
            cur = conn.cursor()
            try:
                cur.execute(f"SELECT symbol,theme FROM core_data.limit_up_detail_v1 WHERE ts >= '{prev} 00:00:00' AND ts <= '{prev} 23:59:59'")
                themes_by_name = defaultdict(set)
                for symbol, theme in cur.fetchall():
                    s = str(symbol).zfill(6)
                    b = bars[prev].get(s) or {}
                    close, pre = b.get('close'), b.get('pre_close')
                    if theme and valid(s) and close is not None and pre and close >= round(pre * (1 + (0.2 if s.startswith(('30', '68')) else 0.1)), 2) - 0.011:
                        themes_by_name[str(theme).split('+')[0].split('(')[0].strip()].add(s)
            finally:
                cur.close()
        finally:
            conn.close()
        top_themes = sorted(themes_by_name.items(), key=lambda item: (-len(item[1]), item[0]))[:3]
        yhot_top3 = {name for name, _ in top_themes}
        hot = {s for _, group in top_themes for s in group}
        returns = [(ticks[s]['px_milli'] / ticks[s]['pc_milli'] - 1) * 100 for s in hot if s in ticks and (ticks[s].get('px_milli') or 0) > 0 and (ticks[s].get('pc_milli') or 0) > 0]
        yhot_top3_45 = mean(returns) if returns else None
    except Exception:
        pass
    market = [(s, (t['px_milli'] / t['pc_milli'] - 1) * 100, t.get('amt_yuan') or 0)
              for s, t in ticks.items() if valid(s) and (t.get('px_milli') or 0) > 0 and (t.get('pc_milli') or 0) > 0]
    if not market:
        raise ValueError('missing_egc45_ticks')
    div = mean(r for _, r, _ in sorted(market, key=lambda x: (-x[2], x[0]))[:50]) - median(r for _, r, _ in market)
    links = defaultdict(set)
    for row in (member_snapshot or {}).get('rows', []):
        s, code = str(row.get('symbol') or ''), str(row.get('plate_code') or '')
        if s and valid(s) and s not in blocked and code in p28:
            links[s].add(code)
    features, capacity = {}, defaultdict(lambda: [0, 0.0])
    for s, codes in links.items():
        b, t = bars[prev].get(s), ticks.get(s)
        if not b or not t:
            continue
        px, pc = t.get('px_milli') or 0, t.get('pc_milli') or 0
        if px <= 0 or pc <= 0:
            continue
        ret = (px / pc - 1) * 100
        amount, vol = t.get('amt_yuan') or 0, t.get('vol_units') or 0
        prev_amt = (b.get('amount_yuan') or 0) / 1e8
        close, pre = b.get('close'), b.get('pre_close')
        if close is None or not pre:
            continue
        pct = b.get('pct_chg')
        pct = pct if pct is not None else (close / pre - 1) * 100
        window = [bars[d][s] for d in dates[-20:] if s in bars[d]]
        highs = [r['high'] for r in window if r.get('high') is not None]
        lows = [r['low'] for r in window if r.get('low') is not None]
        pos = (close - min(lows)) / (max(highs) - min(lows)) if highs and lows and max(highs) > min(lows) else None
        op, hi, lo = t.get('o_milli') or 0, t.get('h_milli') or 0, t.get('l_milli') or 0
        f = {'symbol': s, 'name': names.get(s), 'prev_amt_yi': prev_amt, 'prev_pct': pct,
             'prev_lu': int(close >= round(pre * (1 + (0.2 if s.startswith(('30','68')) else 0.1)), 2) - 0.011),
             'pos20_prev': pos, 'profit_ratio_prev': chips.get(s), 'ret_45': ret,
             'tick_open_ret_45': (op / pc - 1) * 100 if op > 0 else None,
             'amt_45_wan': amount / 1e4, 'vwap_dev_45': 100 * ((px / 1000) / (amount / (vol * 100)) - 1) if amount > 0 and vol > 0 else None,
             'intraday_pos_45': (px - lo) / (hi - lo) if hi > lo > 0 else None, 'ref_px_45': px / 1000}
        features[s] = f
        if ret < 9.2:
            for code in codes:
                if prev_amt >= 8 and amount / 1e4 >= 15000:
                    capacity[code][0] += 1
                if prev_amt >= 5:
                    capacity[code][1] += amount / 1e8
    themes = {}
    for code in p28.keys() & p45.keys():
        a, b, old = p28[code], p45[code], previous.get(code)
        room = capacity[code][0] >= 6 and capacity[code][1] >= 30
        weak = bool(old and (old['trank_chg'] >= 70 or (old['chg'] <= .5 and old['net_yi'] <= 0)))
        wbase = weak and b['chg'] >= .3 and b['chg'] - a['chg'] >= .2 and b['net_yi'] > a['net_yi'] and room and b['trank_str'] <= 35 and b['net_yi'] >= 1
        themes[code] = (room, wbase)
    s1, s2, tfd = [], [], []
    for s, f in features.items():
        if not s.startswith(('00', '60', '300', '301')):
            continue
        codes = sorted((c for c in links[s] if c in themes), key=lambda c: (-p45[c]['net_yi'], c))
        if not codes:
            continue
        eligible = [c for c in codes if themes[c][0] and yhot_top3 is not None
                    and p45[c]['plate_name'] not in yhot_top3
                    and p45[c]['net_yi'] >= 1 and p45[c]['chg'] >= .3
                    and p45[c]['net_yi'] > p28[c]['net_yi']
                    and p45[c]['chg'] - p28[c]['chg'] >= .2]
        v, r, op = f['vwap_dev_45'], f['ret_45'], f['tick_open_ret_45']
        if (eligible and f['prev_amt_yi'] >= 3 and f['prev_pct'] >= 2
                and f['amt_45_wan'] >= 10000 and op is not None and -4 <= op <= 1.5
                and .5 <= r <= 6.5 and r < 9.2 and v is not None and v >= 0 and r - op >= 1):
            code = eligible[0]
            tfd.append({**f, 'theme': p45[code]['plate_name'], 'theme_chg_45': p45[code]['chg'],
                        'plate_net_45': p45[code]['net_yi'], 'mode_tag': 'TFD45'})
        if min(p45[c]['net_yi'] for c in codes) <= -10 or div >= 3.5:
            continue
        room = [c for c in codes if themes[c][0]]
        w = [c for c in codes if themes[c][1]]
        v, r, op = f['vwap_dev_45'], f['ret_45'], f['tick_open_ret_45']
        if f['prev_amt_yi'] >= 5 and v is not None and v >= 0:
            if w and f['prev_pct'] <= .5 and f['profit_ratio_prev'] is not None and f['profit_ratio_prev'] <= .4 and .5 <= r <= 6:
                s1.append((f, w[0]))
            if room and p45[room[0]]['net_yi'] >= 2 and f['prev_lu'] == 0 and -2.5 <= f['prev_pct'] <= 4 and f['pos20_prev'] is not None and f['pos20_prev'] <= .45 and op is not None and -5.5 <= op <= -1.2 and r - op > .5 and r <= 6:
                s2.append((f, room[0]))
    order = lambda pair: (-pair[0]['amt_45_wan'], pair[0]['symbol'])
    s1, s2 = sorted(s1, key=order)[:3], sorted(s2, key=order)[:3]
    result = {}
    for mode, items in (('S1', s1), ('S2', s2)):
        for f, code in items:
            if f['symbol'] in result:
                result[f['symbol']]['mode_tag'] += '+S2'
            else:
                result[f['symbol']] = {**f, 'theme': p45[code]['plate_name'], 'theme_chg_45': p45[code]['chg'], 'plate_net_45': p45[code]['net_yi'], 'mode_tag': mode}
    candidates = tuple(sorted(result.values(), key=lambda f: (-f['amt_45_wan'], f['symbol'])))
    return candidates, {'tfd45_candidates': tuple(sorted(tfd, key=lambda f: (-f['amt_45_wan'], f['symbol']))), 'status': 'READY', 'div45': div, 's1_count': len(s1), 's2_count': len(s2), 'union_count': len(candidates), 'hp_45_top5_net_yi': hp_45_top5_net_yi, 'yhot_top3_45': yhot_top3_45}


def _lkl_retail_sentiment(shadow_dir, trade_date):
    from pathlib import Path
    from .market_evolution import compute_retail_sentiment_state, load_evolution_history
    if not shadow_dir:
        return 'NORMAL'
    try:
        state = compute_retail_sentiment_state(load_evolution_history(Path(shadow_dir) / 'market_evolution_history.jsonl'), trade_date)
    except (OSError, ValueError, TypeError, KeyError):
        return 'NORMAL'
    return 'NORMAL' if state == 'INSUFFICIENT_HISTORY' else state


def load_live_shadow_snapshot(trade_date, td_config, kaipan_cache_dir=None, stock_static_path=None, shadow_dir=None, *, extra_needs=()):
    from datetime import date, timedelta
    from pathlib import Path
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    from engine_core.sentiment_review.adapters.kaipan_cache import load_kaipan_cache
    from engine_core.sentiment_review.adapters.real_loader import _tick, _close
    from engine_core.sentiment_review.factors import (compute_market_global_factor, compute_extremes_factor,
        compute_ladder_relay_factor, compute_top_amount_core_factor, compute_leader_divergence_factor,
        compute_auction_themes_5d_factor, compute_theme_competition_factor)
    reader = TDReader(config=td_config)
    day = date.fromisoformat(trade_date)
    bars = _bars(reader, (day-timedelta(days=90)).isoformat(), (day-timedelta(days=1)).isoformat())
    dates = sorted(d for d in bars if d < trade_date)
    if not dates: raise ValueError('missing prior daily bars')
    prev = dates[-1]
    cutoff = trade_date+'T09:45:30+08:00'
    from .engine import resolve_strategy_specs, resolve_drain_strategy_specs, spec_by_name
    active_specs = resolve_strategy_specs(Path(shadow_dir) / 'strategies.json' if shadow_dir else None)
    config_path = Path(shadow_dir) / 'strategies.json' if shadow_dir else None
    drain_specs = resolve_drain_strategy_specs(config_path, shadow_dir, trade_date)
    catalog = spec_by_name()
    unified_specs = ()
    if shadow_dir:
        from .engine import strategy_run_mode, load_strategies_config, _saved_state
        from .unified_portfolio import UNIFIED_PORTFOLIO_NAME
        if strategy_run_mode(UNIFIED_PORTFOLIO_NAME, load_strategies_config(config_path)) == 'drain':
            saved = _saved_state(shadow_dir, UNIFIED_PORTFOLIO_NAME)
            origins = (saved.get('portfolio_state') or {}).get('position_pillars') or {}
            positions = (saved.get('ledger') or {}).get('positions') or []
            unified_specs = tuple(catalog[origins[p['batch_id']]] for p in positions
                                  if origins.get(p.get('batch_id')) in catalog)
    needs = _collect_data_needs((*active_specs, *drain_specs, *unified_specs), catalog) | set(extra_needs or ())
    member_snapshot, fallback = {'rows': []}, False
    if 'plate_members' in needs:
        member_snapshot = reader.read_members(cutoff, False)
        fallback = not member_snapshot or not member_snapshot.get('rows')
        if fallback: member_snapshot = reader.read_members(None, True)
    members, member_names = _members(member_snapshot)
    live_names, stock_names_source = _live_names(reader, cutoff, stock_static_path)
    names = {**member_names, **live_names}
    if kaipan_cache_dir is None and shadow_dir:
        import json
        config_path = Path(shadow_dir) / 'strategies.json'
        config = json.loads(config_path.read_text(encoding='utf-8')) if config_path.exists() else {}
        kaipan_cache_dir = config.get('kaipan_cache_dir')
    cache = load_kaipan_cache(kaipan_cache_dir) if kaipan_cache_dir else []
    enabled = {spec.name for spec in active_specs}
    resonance_cache, resonance_source = _resonance_cache(reader, cache, dates, trade_date) if 'resonance' in needs else ([], 'disabled')
    cohorts = _cohorts(cache, prev, cutoff)
    kaipan_source = 'kaipan_cache' if cohorts else 'daily_kline_v1_fallback'
    if not cohorts:
        cohorts = _kline_cohorts(bars, dates)
    streaks = cohorts.get('official_streaks')
    t25, t45 = (_fill_missing_orderbook(_ticks(reader, trade_date, AUCTION_TICK_CUTOFF)),
                 _fill_missing_orderbook(_ticks(reader, trade_date, '09:45:30')))
    if not t25 or not t45: raise ValueError('missing intraday ticks')
    t4500 = _fill_missing_orderbook(_ticks_after(reader, trade_date, T4500_TICK_CUTOFF, '09:43:59')) if 't4500' in needs else None
    t4545 = (_fill_missing_orderbook({s: r for s, r in _ticks(reader, trade_date, '09:45:59').items()
              if str(r.get('ts') or '')[11:19] >= '09:45:43'}) if 't4545' in needs else None)
    _ensure_live_0945_ready(trade_date, t45, t4500, needs, t4545=t4545)
    t3005 = _fill_missing_orderbook(_ticks_after(reader, trade_date, '09:30:05', '09:25:00')) if 't3005' in needs else {}
    t3130 = _fill_missing_orderbook(_ticks_after(reader, trade_date, '09:31:30', '09:30:00')) if 't3130' in needs else {}
    t32 = _fill_missing_orderbook(_ticks_after(reader, trade_date, '09:32:00', '09:30:00')) if 't32' in needs else {}
    t3205 = _fill_missing_orderbook(_ticks_after(reader, trade_date, '09:32:05', '09:32:00')) if 't3205' in needs else {}
    prev_t25 = _ticks(reader, prev, AUCTION_TICK_CUTOFF) if 'prev_t25' in needs else {}
    rows = {}
    for symbol, tick in t45.items():
        k = bars[prev].get(symbol, {})
        amount, turnover = k.get('amount_yuan'), k.get('turnover_pct')
        cap = amount/(turnover/100) if amount is not None and turnover is not None and amount > 0 and turnover > 0 else None
        window = [bars[d].get(symbol, {}) for d in dates[-20:]]
        highs, lows = [r.get('high') for r in window], [r.get('low') for r in window]
        close = k.get('close')
        pos = 100*(close-min(lows))/(max(highs)-min(lows)) if len(window) == 20 and close is not None and all(x is not None for x in highs+lows) and max(highs)>min(lows) else None
        rows[symbol] = {**_tick(tick), 'float_cap': cap, 'pos20': pos}
    normalized25 = {s: _tick(r) for s, r in t25.items()}
    ext = compute_extremes_factor(rows)
    market = compute_market_global_factor(rows)
    top = compute_top_amount_core_factor(rows, {s: _close(r) for s, r in bars[prev].items()}, ext['sets']['sealed_up'])
    ladder = compute_ladder_relay_factor(rows, streaks or {}, ext['sets']['sealed_up'])
    divergence = compute_leader_divergence_factor(streaks or {}, rows, ext['sets']['sealed_up'])
    themes = compute_auction_themes_5d_factor(members, {'09:25': normalized25, '09:45': rows})['features']
    gap = compute_theme_competition_factor(themes, None, time='09:45')['top1_vs_top2_gap_pp']
    observed_themes = {t['theme'] for t in themes}
    themes.extend({'theme': name} for name in members if name not in observed_themes)
    raw = {'up_ratio': market['up_ratio'], 'net_lu': ext['sealed_up']-ext['sealed_down'],
           'top100_avg_pct': top['avg_pct'], 'yest_2p_avg_pct': (ladder['2p']['avg_pct'] if ladder['2p']['avg_pct'] is not None else ladder['1b']['avg_pct']) if streaks is not None else None,
           'high_minus_low_pp': divergence['high_minus_low_pp'] if streaks is not None else None,
           'yw_pp': market['yw_pp'], 'pos20_med': market['pos20_med'], 'gap': gap, 'live_limit_down': ext['sealed_down']}
    from .engine import RegimeHistoryStore
    from pathlib import Path
    from statistics import median
    history = RegimeHistoryStore(Path(shadow_dir) / 'macro_regime_history.jsonl').before(trade_date) if shadow_dir else []
    if history:
        last = history[-1]
        raw.update(macro_state=last.get('macro_state'), macro_as_of=last['trade_date'], macro_above_ma20_pct=last.get('above_ma20_pct'), macro_idx=last.get('mkt_ew_idx'), macro_ma20=last.get('mkt_ma20'), prev_eod_temp=last.get('eod_temp'))
    candidates = _candidates(members, names, t25, t45, cohorts, themes)
    for c in candidates:
        c['pos20_prev'] = rows.get(c['symbol'], {}).get('pos20')
    for theme in themes:
        group = [c for c in candidates if c['theme'] == theme.get('theme')]
        positions = [c['pos20_prev'] for c in group if c['pos20_prev'] is not None and c.get('ask1') is not None and c['ask1'] > 0 and c.get('av1') is not None and c['av1'] > 0]
        returns = [c['ret_45'] for c in group if c['ret_45'] is not None]
        theme['pos20_prev'] = median(positions) if positions else None
        theme['up45'] = 100 * sum(x > 0 for x in returns) / len(returns) if returns else None
        theme['members'] = len(members.get(theme.get('theme'), ()))
    from .market_history import read_preopen_market_history_artifact
    artifact = read_preopen_market_history_artifact(shadow_dir, trade_date) if shadow_dir else None
    if artifact and artifact.get('prev_date') != prev:
        artifact = None
    raw['preopen_market_history'] = artifact
    egc45_candidates, egc45_meta = (_build_egc45_inputs(reader, trade_date, bars, dates, member_snapshot, names, artifact)
                                    if 'egc45' in needs else ((), None))
    t3505, solo = {}, []
    if 'solo_vol3x' in needs:
        t3505 = _fill_missing_orderbook(_ticks_after(reader, trade_date, '09:35:05', '09:35:00'))
        registry, solo_members, solo_names = _solo_reference(reader, trade_date + 'T09:25:00+08:00')
        solo_members = _solo_anchor_members(reader, registry, solo_members, dates)
        prior_auctions = [_ticks(reader, d, AUCTION_TICK_CUTOFF) for d in dates[-5:]]
        solo = _solo_candidates(registry, solo_members, {**names, **solo_names}, t25, prior_auctions, t3505, artifact)
    _ice_fields(candidates, bars, dates, t4500 or {}, artifact)
    auction = _auction_candidates(bars, dates, names, t25, t32, t3005, t3205, prev_t25, 'theme_auction' in needs) if 'auction' in needs else []
    if 'theme_auction' in needs:
        _attach_theme_auction_features(reader, trade_date, bars, dates, auction, t25)
    _attach_market_history_tags(auction, artifact)
    from .resonance import build_resonance_candidates
    resonance = build_resonance_candidates(bars, dates, resonance_cache, {c['symbol']: c for c in auction}, include_theme_followers=True) if 'resonance' in needs else []
    tld, tld25, tld30, tld_meta = (), None, None, None
    if 'tld_auction' in needs:
        from .engine import _saved_state, load_tld_trauma_store
        from .regime import evaluate_tld_trauma_state
        positions = ((_saved_state(shadow_dir, 'tld_auction_lift').get('ledger') or {}).get('positions') or []) if shadow_dir else []
        tld, tld25, tld30 = _build_tld_auction_inputs(reader, trade_date, bars, dates[-20:], names, held_symbols=[p['symbol'] for p in positions])
        state, last_event = evaluate_tld_trauma_state(load_tld_trauma_store(shadow_dir)['events'] if shadow_dir else [], trade_date)
        tld_meta = {'pool_count': _tld_pool_count(tld), 'pool_cap': 30, 'trauma_state': state, 'last_event': last_event}
    lkl_space, lkl_break, lkl_meta, lkl_quotes, cyb_quotes = (), (), None, None, None
    if 'lkl_auction' in needs:
        from .engine import _saved_state
        held = ((_saved_state(shadow_dir, 'lkl_space_dragon').get('ledger') or {}).get('positions') or []) if shadow_dir else []
        lkl_space, lkl_break, lkl_meta, lkl_quotes, cyb_quotes = _build_lkl_auction_inputs(reader, trade_date, bars, dates, names, held_symbols=[p['symbol'] for p in held])
        lkl_meta['retail_sentiment'] = _lkl_retail_sentiment(shadow_dir, trade_date)
    return MarketSnapshot(trade_date, prev, cutoff, raw, themes, candidates, t45,
                          lkl_space_candidates=lkl_space, lkl_break_candidates=lkl_break, lkl_meta=lkl_meta, quotes_0925_lkl=lkl_quotes,
                          cyb_space_1b_candidates=(lkl_meta or {}).get('cyb_1b_pre', ()), quotes_0925_cyb=cyb_quotes,
                          tld_auction_candidates=tld, tld_meta=tld_meta, quotes_0925_tld=tld25, quotes_093005_tld=tld30,
                          quotes_094500=t4500, quotes_094545=t4545, egc45_candidates=egc45_candidates, egc45_meta=egc45_meta,
                          tfd45_candidates=(egc45_meta or {}).get('tfd45_candidates', ()),
                          quotes_093005=t3005, quotes_093130=t3130, quotes_093205=t3205,
                          auction_candidates=auction, resonance_candidates=resonance, quotes_093505=t3505, solo_vol3x_candidates=solo,
                          source_metadata={'membership': 'latest_fallback' if fallback else 'as_of', 'kaipan': kaipan_source, 'resonance_source': resonance_source,
                                           'solo_source_cutoff': trade_date + 'T09:25:00+08:00' if 'solo_vol3x_lift35' in enabled else None,
                                           'solo_data_status': ('CANDIDATES_PRESENT' if solo else 'EMPTY_OR_INSUFFICIENT') if 'solo_vol3x_lift35' in enabled else 'DISABLED',
                                           'stock_names': stock_names_source,
                                           'egc45_status': (egc45_meta or {}).get('status', 'DISABLED')})


def update_macro_regime_history(td_config, out_path, start_date='2026-05-12', end_date=None):
    from datetime import date, timedelta
    from pathlib import Path
    import json
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    from .regime import compute_macro_b1_series
    end_date = end_date or date.today().isoformat()
    start = date.fromisoformat(start_date)
    bars = _bars(TDReader(config=td_config), (start - timedelta(days=90)).isoformat(), end_date)
    records = [r for r in compute_macro_b1_series(bars) if start_date <= r['trade_date'] <= end_date]
    if not records:
        raise ValueError('no macro history bars in requested range')
    path = Path(out_path)
    existing = {}
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            if line.strip():
                row = json.loads(line); existing[row['trade_date']] = row
    existing.update({r['trade_date']: r for r in records})
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(''.join(json.dumps(existing[d], ensure_ascii=False, allow_nan=False) + '\n' for d in sorted(existing)), encoding='utf-8')
    tmp.replace(path)
    return records


def _load_daily_dde(reader, prev_date):
    return {str(row['symbol']): row.get('ddje') for row in reader.read('daily_dde', prev_date, prev_date)}


def _load_auction_v2(reader, trade_date, tags, symbols=None, cutoff=None):
    from datetime import date, timedelta
    import taos
    day = date.fromisoformat(trade_date)
    if not set(tags) <= {'0920', '0924', '0925'}:
        raise ValueError('invalid auction tag')
    if not tags or (symbols is not None and not symbols):
        return {}
    if symbols is not None and any(not isinstance(s, str) or len(s) != 6 or not s.isascii() or not s.isdigit() for s in symbols):
        raise ValueError('invalid auction symbol')
    symbol_sql = '' if symbols is None else " AND symbol IN (" + ','.join("'" + s + "'" for s in sorted(symbols)) + ")"
    cutoff_sql = f" AND ts <= '{day} {cutoff}'" if cutoff else ''
    tags_sql = ','.join("'" + t + "'" for t in tags)
    sql = ("SELECT symbol,auction_tag,ts,px_milli,chg_bp,match_amt_yuan,rest_bid_amt_yuan,rest_ask_amt_yuan,limit_state "
           f"FROM market_data1.auction_snapshot_v2 WHERE ts >= '{day}' AND ts < '{day + timedelta(days=1)}' "
           f"AND auction_tag IN ({tags_sql}){symbol_sql}{cutoff_sql} ORDER BY ts DESC")
    conn = taos.connect(**reader.connect_options)
    try:
        rows = conn.query(sql).fetch_all()
    finally:
        conn.close()
    result = {}
    keys = ('symbol', 'auction_tag', 'ts', 'px_milli', 'chg_bp', 'match_amt_yuan', 'rest_bid_amt_yuan', 'rest_ask_amt_yuan', 'limit_state')
    for values in rows:
        row = dict(zip(keys, values))
        result.setdefault((str(row['symbol']), str(row['auction_tag'])), row)
    return result


def _tld_open_ticks(reader, trade_date, symbols):
    from datetime import date
    import taos
    date.fromisoformat(trade_date)
    symbols = sorted(s for s in symbols if len(s) == 6 and s.isdigit())
    if not symbols:
        return {}
    symbols_sql = ','.join("'" + s + "'" for s in symbols)
    sql = ("SELECT symbol,ts,px_milli,ap1_milli,av1,bp1_milli,bv1 FROM market_data1.stock_tick_v2 "
           f"WHERE ts >= '{trade_date} 09:30:05' AND ts <= '{trade_date} 09:30:30' "
           f"AND symbol IN ({symbols_sql}) ORDER BY ts ASC")
    conn = taos.connect(**reader.connect_options)
    try:
        rows = conn.query(sql).fetch_all()
    finally:
        conn.close()
    result = {}
    for symbol, ts, px, ap, av, bp, bv in rows:
        result.setdefault(str(symbol), {'px': px / 1000 if px is not None else None,
            'ap1': ap / 1000 if ap is not None else None, 'av1': av,
            'bp1': bp / 1000 if bp is not None else None, 'bv1': bv})
    return result


def _build_tld_auction_inputs(reader, trade_date, bars, dates, names, *, include_post_0924=True, held_symbols=(), stock_static_meta=None):
    from types import SimpleNamespace
    from .selector import TldAuctionLiftSelector
    if len(dates) < 2:
        raise ValueError('missing prior daily bars')
    d2, d1 = dates[-2:]
    dde = _load_daily_dde(reader, d1)
    auctions = _load_auction_v2(reader, trade_date, ('0920', '0924', '0925') if include_post_0924 else ('0920', '0924'))
    if not include_post_0924 and not any(tag == '0924' for _, tag in auctions):
        raise ValueError('0924 auction snapshot not ready')
    candidates = []
    for symbol, a in bars[d2].items():
        b = bars[d1].get(symbol)
        name = names.get(symbol) or ''
        meta = (stock_static_meta or {}).get(symbol, {})
        if (not b or not symbol.startswith(('00', '60', '300', '301')) or meta.get('is_st') or not name
                or 'ST' in name.upper() or '退' in name or name.upper().startswith(('N', 'C'))
                or sum(symbol in bars[d] and bars[d][symbol].get('close') is not None for d in dates) < 10):
            continue
        pct2, amt2, pct1, close1, amt1 = (a.get('pct_chg'), a.get('amount_yuan'), b.get('pct_chg'), b.get('close'), b.get('amount_yuan'))
        if any(v is None for v in (pct2, amt2, pct1, close1)) or pct2 < 6.5 or amt2 < 1e8 or pct1 > -5 or close1 <= 0:
            continue
        limit_pct = 20 if symbol.startswith(('300', '301')) else 10
        q20, q24, q25 = (auctions.get((symbol, tag), {}) for tag in ('0920', '0924', '0925'))
        def price(q):
            v = q.get('px_milli')
            return v / 1000 if v is not None else None
        def change(q):
            v = q.get('chg_bp')
            return v / 100 if v is not None else None
        px24, px25, ch20, ch24, ch25 = price(q24), price(q25), change(q20), change(q24), change(q25)
        dd = dde.get(symbol)
        sig = q24.get('limit_state') is not None and q24['limit_state'] != 1 and px24 is not None and px24 > 0 and ch24 is not None and ch24 < limit_pct - .8 and (q24.get('match_amt_yuan') or 0) > 0
        fill = q25.get('limit_state') is not None and q25['limit_state'] != 1 and px25 is not None and px25 > 0 and ch25 is not None and ch25 < limit_pct - .3
        candidates.append(dict(symbol=symbol, name=name, limit_pct=limit_pct, pct_chg_t2=pct2, amt_t2_yi=amt2/1e8, pct_chg_t1=pct1, close_t1=close1,
            dde_ratio_t1=100*dd/amt1 if dd is not None and amt1 is not None and amt1 > 0 else None, chg_20=ch20, chg_24=ch24,
            d_chg_20_24=ch24-ch20 if ch24 is not None and ch20 is not None else None, px_24=px24, px_25=px25,
            match_amt_24_yuan=q24.get('match_amt_yuan'), match_amt_24_wan=q24['match_amt_yuan']/10000 if q24.get('match_amt_yuan') is not None else None,
            sig24_buyable=int(sig), buy25_fillable=int(fill)))
    buy25, buy30 = {}, {}
    if include_post_0924:
        selected = TldAuctionLiftSelector().select(SimpleNamespace(tld_auction_candidates=candidates))
        selected_symbols = {p[0] for p in selected.picks}
        ticks = _tld_open_ticks(reader, trade_date, selected_symbols)
        for c in candidates:
            symbol, px25, px24 = c['symbol'], c['px_25'], c['px_24']
            limit_up = c['close_t1'] * (1 + c['limit_pct']/100)
            valid = c['buy25_fillable'] == 1 and px25 is not None and px24 is not None and px25 <= min(limit_up, px24*1.03)+1e-9
            if valid:
                buy25[symbol] = {'ap1': px25, 'av1': 1.0, 'px': px25}
            if symbol in selected_symbols:
                tick = ticks.get(symbol, {})
                ap, av = tick.get('ap1'), tick.get('av1')
                if valid and ap is not None and ap > 0 and av is not None and av > 0 and ap <= min(limit_up, px25*1.02)+1e-9:
                    buy30[symbol] = tick
        for symbol in held_symbols:
            q = auctions.get((symbol, '0925'), {})
            raw = q.get('px_milli')
            px = raw/1000 if raw is not None else None
            prev = bars[d1].get(symbol, {}).get('close')
            limit_pct = 20 if symbol.startswith(('30', '68')) else 10
            locked = (q.get('limit_state') == -1 or (prev is not None and px is not None and (q.get('rest_ask_amt_yuan') or 0) > 0 and (q.get('rest_bid_amt_yuan') or 0) <= 0 and px <= prev*(1-limit_pct/100)*1.002))
            valid = (px is not None and px > 0 and prev is not None
                     and q.get('limit_state') is not None
                     and q.get('rest_bid_amt_yuan') is not None
                     and q.get('rest_ask_amt_yuan') is not None and not locked)
            buy25.setdefault(symbol, {}).update({'bp1': px if valid else None, 'bv1': 1.0 if valid else 0.0, 'px': px if valid else None})
    return candidates, buy25, buy30


def _tld_pool_count(candidates):
    return sum(c['dde_ratio_t1'] is not None and c['dde_ratio_t1'] >= -10 for c in candidates)


def load_eod_tld_watch_summary(trade_date, td_config, shadow_dir, stock_static_path=None):
    from datetime import date, timedelta
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    from .engine import load_tld_trauma_store
    from .regime import evaluate_tld_trauma_state
    try:
        day = date.fromisoformat(trade_date)
        reader = TDReader(config=td_config)
        bars = _bars(reader, (day - timedelta(days=45)).isoformat(), trade_date)
        dates = sorted(d for d in bars if d <= trade_date)[-20:]
        if len(dates) < 2 or dates[-1] != trade_date:
            return None
        names, _ = _live_names(reader, trade_date + 'T23:59:59+08:00', stock_static_path)
        prev, current = bars[dates[-2]], bars[trade_date]
        count = 0
        for symbol, b in current.items():
            a, name = prev.get(symbol), names.get(symbol) or ''
            if (not a or not symbol.startswith(('00', '60', '300', '301')) or not name
                    or 'ST' in name.upper() or '退' in name or name.upper().startswith(('N', 'C'))
                    or sum(symbol in bars[d] and bars[d][symbol].get('close') is not None for d in dates) < 10):
                continue
            pct2, amt2, pct1 = a.get('pct_chg'), a.get('amount_yuan'), b.get('pct_chg')
            if pct2 is not None and amt2 is not None and pct1 is not None and pct2 >= 6.5 and amt2 >= 1e8 and pct1 <= -5:
                count += 1
        state, last_event = evaluate_tld_trauma_state(load_tld_trauma_store(shadow_dir)['events'], trade_date, include_trade_date=True)
        return {'trade_date': trade_date, 'next_kline_pre_pool_count': count, 'pool_cap': 30,
                'next_trauma_state': state, 'last_event': last_event,
                'next_day_watch': state == 'ON' and count > 0, 'pool_warn': count > 30}
    except Exception:
        return None


def load_live_tld_0924_inputs(trade_date, td_config, shadow_dir, stock_static_path=None, *, require_email=True):
    from datetime import date, timedelta
    from pathlib import Path
    from types import SimpleNamespace
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    from .engine import load_strategies_config, is_strategy_email_enabled, is_strategy_enabled, load_tld_trauma_store
    from .regime import evaluate_tld_trauma_state
    from .selector import TldAuctionLiftSelector
    day = date.fromisoformat(trade_date)
    config = load_strategies_config(Path(shadow_dir) / 'strategies.json')
    enabled = is_strategy_enabled('tld_auction_lift', config, False)
    email_enabled = is_strategy_email_enabled('tld_auction_lift', config, False)
    base = {'trade_date': trade_date, 'asof_ts': trade_date + 'T09:24:20+08:00',
            'enabled': enabled, 'email_enabled': email_enabled,
            'single_slot_weight_pct': 0.0, 'picks': [],
            'total_picks': 0, 'candidate_pool_count': 0}
    if not enabled or (require_email and not email_enabled):
        return base
    reader = TDReader(config=td_config)
    bars = _bars(reader, (day-timedelta(days=45)).isoformat(), (day-timedelta(days=1)).isoformat())
    dates = sorted(d for d in bars if d < trade_date)[-20:]
    if len(dates) < 2:
        raise ValueError('missing prior daily bars')
    names, _ = _live_names(reader, trade_date + 'T09:24:20+08:00', stock_static_path)
    candidates, _, _ = _build_tld_auction_inputs(reader, trade_date, bars, dates, names, include_post_0924=False)
    selection = TldAuctionLiftSelector().select(SimpleNamespace(tld_auction_candidates=candidates))
    pool_count = _tld_pool_count(candidates)
    state, last_event = evaluate_tld_trauma_state(load_tld_trauma_store(shadow_dir)['events'], trade_date)
    reason = 'pool_overflow' if pool_count > 30 else 'trauma_sleep' if state != 'ON' else ''
    picks = list(selection.evidence)
    return {**base, 'prior_trade_date': dates[-1], 'pool_count': pool_count, 'pool_cap': 30,
            'trauma_state': state, 'last_event': last_event, 'gate_open': not reason, 'gate_block_reason': reason,
            'single_slot_weight_pct': 100.0 / len(picks) if picks else 0.0,
            'picks': picks, 'total_picks': len(picks), 'candidate_pool_count': selection.funnel_counts['eligible']}


def _load_monitored_symbols_asof(reader, prev_date, trade_date):
    import taos
    conn = taos.connect(**reader.connect_options)
    try:
        cur = conn.cursor()
        try:
            try:
                cur.execute(f"SELECT symbol FROM stock_market_history_2026.key_monitoring_daily_v1 WHERE ts >= '{prev_date} 00:00:00' AND ts <= '{prev_date} 23:59:59'")
                rows = cur.fetchall()
            except Exception:
                rows = ()
            if not rows:
                cur.execute(f"SELECT symbol FROM stock_market_history_2026.key_monitoring_period_v1 WHERE first_request_date < '{trade_date}' AND period_start_date <= '{trade_date}' AND period_end_date >= '{trade_date}'")
                rows = cur.fetchall()
            return {str(r[0]).zfill(6) for r in rows}
        finally:
            cur.close()
    finally:
        conn.close()


def _build_lkl_auction_inputs(reader, trade_date, bars, dates, names, *, include_post_0924=True, held_symbols=()):
    from datetime import date, timedelta
    from .lkl import compute_lkl_context, limit_pct_for_symbol
    day = date.fromisoformat(trade_date)
    if len(dates) < 60:
        bars = _bars(reader, (day - timedelta(days=105)).isoformat(), (day - timedelta(days=1)).isoformat())
        dates = sorted(d for d in bars if d < trade_date)
    if not dates:
        raise ValueError('missing prior daily bars')
    ctx = compute_lkl_context(bars, dates, names, _load_monitored_symbols_asof(reader, dates[-1], trade_date))
    candidates = (*ctx['space_pre'], *ctx['break_pre'], *ctx['cyb_1b_pre'])
    symbols = {c['symbol'] for c in candidates}
    auctions = _load_auction_v2(reader, trade_date, ('0920', '0924'), symbols, cutoff='09:24:20')
    if include_post_0924:
        auctions.update(_load_auction_v2(reader, trade_date, ('0925',), symbols | set(held_symbols)))
    for c in candidates:
        q20, q24 = (auctions.get((c['symbol'], tag), {}) for tag in ('0920', '0924'))
        def convert(q, field, divisor):
            value = q.get(field)
            return value / divisor if value is not None else None
        ch20, ch24 = convert(q20, 'chg_bp', 100), convert(q24, 'chg_bp', 100)
        c.update(px_20=convert(q20, 'px_milli', 1000), px_24=convert(q24, 'px_milli', 1000),
                 chg_20=ch20, chg_24=ch24, d_chg_20_24=ch24-ch20 if ch20 is not None and ch24 is not None else None,
                 limit_state_24=q24.get('limit_state'), match_amt_24_wan=convert(q24, 'match_amt_yuan', 10000),
                 mkt_max_lb_t1=ctx['mkt_max_lb_t1'], mkt_max_lb_t2=ctx['mkt_max_lb_t2'])
    quotes = {}
    if include_post_0924:
        for symbol in symbols | set(held_symbols):
            q = auctions.get((symbol, '0925'), {})
            px, chg = q.get('px_milli'), q.get('chg_bp')
            if q.get('limit_state') is not None and q['limit_state'] != 1 and px is not None and px > 0 and chg is not None and chg / 100 < limit_pct_for_symbol(symbol) - .3:
                price = px / 1000
                quotes[symbol] = {'ap1': price, 'px': price, 'av1': 1000000, 'bp1': price, 'bv1': 1000000}
    cyb_quotes = {}
    for c in ctx['cyb_1b_pre']:
        q = quotes.get(c['symbol'])
        px24 = c.get('px_24')
        if q and isinstance(px24, (int, float)) and px24 > 0 and q['px'] <= min(c['limit_up_t'], round(px24 * 1.03, 2)) + 1e-9:
            cyb_quotes[c['symbol']] = q
    return ctx['space_pre'], ctx['break_pre'], ctx, quotes, cyb_quotes


def _lkl_held_status(shadow_dir, ctx):
    from .engine import _saved_state
    positions = ((_saved_state(shadow_dir, 'lkl_space_dragon').get('ledger') or {}).get('positions') or []) if shadow_dir else []
    result = []
    for position in positions:
        symbol = position['symbol']
        sealed = ctx.get('held_prev_close_lu', {}).get(symbol)
        text = '昨日收盘封板，继续格局，今日不买新票' if sealed is True else '昨日未封板或行情缺失，今日09:45卖出旧仓，明日再接新龙'
        result.append({'symbol': symbol, 'sealed': sealed, 'text': text})
    return result


def load_live_lkl_0924_inputs(trade_date, td_config, shadow_dir, stock_static_path=None, *, require_email=True):
    from datetime import date, timedelta
    from pathlib import Path
    from types import SimpleNamespace
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    from .engine import load_strategies_config, is_strategy_enabled, is_strategy_email_enabled
    from .regime import LklSpaceDragonRegime, LklFirstBreakRegime, CybSpace1bRegime
    from .selector import LklSpaceDragonSelector, LklFirstBreakSelector, CybSpace1bSelector
    config = load_strategies_config(Path(shadow_dir) / 'strategies.json')
    names = ('lkl_space_dragon', 'lkl_first_break_rebound', 'cyb_20cm_space_1b')
    enabled = {n: is_strategy_enabled(n, config, False) and (not require_email or is_strategy_email_enabled(n, config, False)) for n in names}
    payload = {'trade_date': trade_date, 'enabled': any(enabled.values()), 'pillars': {}, 'space_held_status': []}
    if not payload['enabled']:
        return payload
    day = date.fromisoformat(trade_date)
    reader = TDReader(config=td_config)
    bars = _bars(reader, (day-timedelta(days=105)).isoformat(), (day-timedelta(days=1)).isoformat())
    dates = sorted(d for d in bars if d < trade_date)
    stock_names, _ = _live_names(reader, trade_date+'T09:24:20+08:00', stock_static_path)
    space, broken, ctx, _, _ = _build_lkl_auction_inputs(reader, trade_date, bars, dates, stock_names, include_post_0924=False)
    ctx['retail_sentiment'] = _lkl_retail_sentiment(shadow_dir, trade_date)
    snapshot = SimpleNamespace(lkl_meta=ctx, lkl_space_candidates=space, lkl_break_candidates=broken, cyb_space_1b_candidates=ctx['cyb_1b_pre'])
    for name, regime, selector in zip(names, (LklSpaceDragonRegime(), LklFirstBreakRegime(), CybSpace1bRegime()), (LklSpaceDragonSelector(), LklFirstBreakSelector(), CybSpace1bSelector())):
        gate = enabled[name] and regime.detect(snapshot).target_exposure > 0
        selection = selector.select(snapshot)
        payload['pillars'][name] = {'enabled': enabled[name], 'gate_open': gate, 'gate_block_reason': '' if gate else '门控关闭',
                                     'picks': list(selection.picks) if gate else [], 'evidence': list(selection.evidence) if gate else []}
    payload['lkl_meta'] = ctx
    if enabled[names[0]]:
        payload['space_held_status'] = _lkl_held_status(shadow_dir, ctx)
        if payload['space_held_status']:
            payload['pillars'][names[0]]['picks'] = []
            payload['pillars'][names[0]]['evidence'] = []
    return payload


def load_eod_lkl_watch_summary(trade_date, td_config, shadow_dir, stock_static_path=None):
    from datetime import date, timedelta
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    from .lkl import compute_lkl_context
    day = date.fromisoformat(trade_date)
    reader = TDReader(config=td_config)
    bars = _bars(reader, (day-timedelta(days=105)).isoformat(), trade_date)
    dates = sorted(d for d in bars if d <= trade_date)
    if not dates or dates[-1] != trade_date:
        raise ValueError('missing closing daily bars')
    names, _ = _live_names(reader, trade_date+'T23:59:59+08:00', stock_static_path)
    ctx = compute_lkl_context(bars, dates, names, _load_monitored_symbols_asof(reader, trade_date, (day+timedelta(days=1)).isoformat()))
    return {'trade_date': trade_date, 'lkl_meta': ctx, 'space_held_status': _lkl_held_status(shadow_dir, ctx)}
