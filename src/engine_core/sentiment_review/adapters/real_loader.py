"""Read-only bridge from TD and captured Kaipan data to research timelines."""
from collections import defaultdict
import csv
from datetime import datetime, time, timedelta
from pathlib import Path
import gzip
import pickle

from .kaipan_cache import available_kaipan_plates, load_kaipan_cache, parse_historical_cohorts
from .pit_themes import PITLimitUpThemeTracker
from .td_reader import TDReader
from ..pipeline import build_timeseries_dataset
from ..factors._common import mean, pct


def _day(row):
    return str(row.get('trade_date') or row.get('ts'))[:10]


def _tick(row):
    result = {}
    for dest, source in [('px', 'px_milli'), ('pc', 'pc_milli'), ('open', 'o_milli'),
                         ('high', 'h_milli'), ('low', 'l_milli'), ('bid_price', 'bp1_milli'),
                         ('ask_price', 'ap1_milli')]:
        value = row.get(source)
        result[dest] = value / 1000 if value is not None and (dest not in ('open', 'high', 'low') or value != 0) else None
    for key in ('open', 'high', 'low'):
        if result[key] is None:
            result[key] = result['px']
    result.update(amount_yuan=row.get('amt_yuan'), bid_volume=row.get('bv1'), ask_volume=row.get('av1'))
    return result


def _close(row):
    return {'px': row.get('close'), 'pc': row.get('pre_close'), 'open': row.get('open'),
            'high': row.get('high'), 'low': row.get('low'), 'pct': row.get('pct_chg'),
            'amount_yuan': row.get('amount_yuan')}


def _classic_members():
    root = Path(__file__).resolve().parents[4] / 'plate' / 'data'
    with (root / 'plate_registry.csv').open(encoding='utf-8', newline='') as source:
        names = {r['plate_code']: r['name'] for r in csv.DictReader(source)}
    members = defaultdict(list)
    with (root / 'stock_plate_membership.csv').open(encoding='utf-8', newline='') as source:
        for row in csv.DictReader(source):
            name = names.get(row['plate_code'])
            if name and row['symbol']:
                members[name].append(row['symbol'])
    return dict(members)


def _apply_pit_themes(members, pit_themes):
    overrides = {s: t['primary_theme'] for s, t in pit_themes.items() if t.get('primary_theme')}
    result = {name: [s for s in symbols if s not in overrides] for name, symbols in members.items()}
    for symbol, name in overrides.items():
        result.setdefault(name, []).append(symbol)
    return result


def build_from_td_and_cache(td_config, kaipan_cache, kaipan_live_root, *, allow_retrospective=True, reader=None, cuts=None, cache_dir=None):
    """Build an offline dataset; historical source availability is explicitly labelled.

    A reader supplies read(dataset, start, end), read_ticks(day, cutoff), and
    read_members(asof, retrospective). All TD calls are reads.
    """
    reader = reader or TDReader(config=str(td_config))
    cuts = tuple(cuts) if cuts is not None else (('09:25', '09:25:05'), ('09:35', '09:35:00'), ('09:45', '09:45:30'))
    if any(cut == '15:00' for cut, _ in cuts):
        raise ValueError('15:00 must use daily kline, not ticks')
    def ticks(day, clock):
        if cache_dir is None:
            return reader.read_ticks(day, clock)
        path = Path(cache_dir) / f"{day}_{clock.replace(':', '')}.pkl.gz"
        if path.exists():
            with gzip.open(path, 'rb') as source:
                return pickle.load(source)
        rows = reader.read_ticks(day, clock)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + '.tmp')
        with gzip.open(tmp, 'wb') as output:
            pickle.dump(rows, output, protocol=pickle.HIGHEST_PROTOCOL)
        tmp.rename(path)
        return rows
    history = load_kaipan_cache(kaipan_cache)
    dates = sorted({str(r['trade_date']) for r in history if r.get('trade_date') and r.get('his_plates') is not None})
    if not dates:
        raise ValueError('no historical Kaipan trading dates')
    live = []
    for path in sorted(Path(kaipan_live_root).glob('kaipan-hot-capture-20*')):
        if path.is_dir():
            live.extend(load_kaipan_cache(path))
    tables = {}
    for name in ('daily_kline', 'daily_dde', 'chip', 'price_volume'):
        by_date = defaultdict(dict)
        for offset in range(0, len(dates), 10):
            for row in reader.read(name, dates[offset], dates[min(offset + 9, len(dates)-1)]):
                d, symbol = _day(row), str(row.get('symbol') or '')
                if symbol:
                    by_date[d][symbol] = row
        tables[name] = by_date
    # Load pre-sample bars so the first study date can use a full prior window.
    start = (datetime.fromisoformat(dates[0]) - timedelta(days=75)).date().isoformat()
    for row in reader.read('daily_kline', start, (datetime.fromisoformat(dates[0]) - timedelta(days=1)).date().isoformat()):
        if row.get('symbol'):
            tables['daily_kline'][_day(row)][str(row['symbol'])] = row
    bar_dates = sorted(tables['daily_kline'])
    latest_members = None
    tracker = PITLimitUpThemeTracker(history) if allow_retrospective else None
    def hot_mapping(snapshot):
        mapping = defaultdict(list)
        for r in (snapshot or {}).get('rows', []):
            label = str(r.get('plate_member_label') or r.get('plate_name') or '').replace('、', ',').split(',')[0].strip()
            if label and r.get('symbol'):
                mapping[label].append(str(r['symbol']))
        return mapping
    shared_members = _classic_members() if allow_retrospective else None
    days = {}
    for i, day in enumerate(dates):
        preceding = [d for d in bar_dates if d < day]
        prev = dates[i-1] if i else (preceding[-1] if preceding else None)
        member_snapshot = latest_members if allow_retrospective else reader.read_members(day + 'T09:25:00+08:00', False)
        members = shared_members if allow_retrospective else hot_mapping(member_snapshot)
        prior = {}
        if prev:
            for symbol, k in tables['daily_kline'].get(prev, {}).items():
                pv = tables['price_volume'].get(prev, {}).get(symbol, {})
                chip = tables['chip'].get(prev, {}).get(symbol, {})
                if not allow_retrospective:
                    cutoff = datetime.fromisoformat(day + 'T09:25:00+08:00')
                    def visible(row):
                        try:
                            t = datetime.fromisoformat(row.get('available_at', ''))
                            return t.tzinfo is not None and t <= cutoff
                        except (TypeError, ValueError):
                            return False
                    pv = pv if visible(pv) else {}
                    chip = chip if visible(chip) else {}
                ma = pv.get('ma20'); close = k.get('close')
                bars = [tables['daily_kline'].get(d, {}).get(symbol, {}) for d in preceding[-20:]]
                highs = [r.get('high') for r in bars if r.get('high') is not None]
                lows = [r.get('low') for r in bars if r.get('low') is not None]
                pos20 = ((close - min(lows)) / (max(highs) - min(lows)) * 100
                         if len(highs) == len(lows) == 20 and close is not None and max(highs) > min(lows) else None)
                dde_rows = [tables['daily_dde'].get(d, {}).get(symbol, {}).get('ddje') for d in preceding[-5:]]
                prior[symbol] = {'ma20': ma, 'pos20': pos20, 'chip_profit_ratio': chip.get('profit_ratio'),
                    'above_ma20': close >= ma if close is not None and ma is not None else None,
                    'dde5_yuan': sum(dde_rows) if len(dde_rows) == 5 and all(v is not None for v in dde_rows) else None}
        def float_cap(k):
            amount, turnover = k.get('amount_yuan'), k.get('turnover_pct')
            return amount / (turnover / 100) if amount is not None and turnover is not None and amount > 0 and turnover > 0 else None
        caps = {symbol: float_cap(k) for symbol, k in tables['daily_kline'].get(prev, {}).items()} if prev else {}
        snapshots = {}
        for cut, clock in cuts:
            rows = ticks(day, clock)
            normalized = {}
            for row in rows:
                try:
                    stamp = datetime.fromisoformat(str(row.get('ts')))
                except ValueError:
                    continue
                if stamp.date().isoformat() != day or stamp.time() > time.fromisoformat(clock):
                    continue
                symbol = str(row.get('symbol') or '')
                if symbol:
                    tick = _tick(row)
                    if tick['pc'] is None:
                        tick['pc'] = tables['daily_kline'].get(day, {}).get(symbol, {}).get('pre_close')
                    normalized[symbol] = {**tick, 'float_cap': caps.get(symbol), **{k: v for k, v in prior.get(symbol, {}).items() if k in ('ma20', 'chip_profit_ratio', 'pos20')}}
            if normalized:
                snapshots[cut] = normalized
        close_rows = {}
        for symbol, k in tables['daily_kline'].get(day, {}).items():
            pv = tables['price_volume'].get(day, {}).get(symbol, {})
            chip = tables['chip'].get(day, {}).get(symbol, {})
            if not allow_retrospective:
                cutoff = datetime.fromisoformat(day + 'T15:00:00+08:00')
                def visible_close(row):
                    try:
                        t = datetime.fromisoformat(row.get('available_at', ''))
                        return t.tzinfo is not None and t <= cutoff
                    except (TypeError, ValueError):
                        return False
                pv = pv if visible_close(pv) else {}
                chip = chip if visible_close(chip) else {}
            bars = [tables['daily_kline'].get(d, {}).get(symbol, {}) for d in preceding[-20:]]
            highs = [r.get('high') for r in bars if r.get('high') is not None]
            lows = [r.get('low') for r in bars if r.get('low') is not None]
            close = k.get('close')
            pos = (100 * (close-min(lows))/(max(highs)-min(lows)) if len(highs) == len(lows) == 20 and close is not None and max(highs) > min(lows) else None)
            close_rows[symbol] = {**_close(k), 'float_cap': float_cap(k) or caps.get(symbol), 'pos20': pos, 'ma20': pv.get('ma20'), 'chip_profit_ratio': chip.get('profit_ratio')}
        if close_rows:
            snapshots['15:00'] = close_rows
        hot = {}
        if prev:
            if allow_retrospective:
                matching = [r for r in history if r.get('trade_date') == prev]
                # The event date remains strictly before the target day.
                if matching:
                    hot['prev_close'] = available_kaipan_plates(matching, prev, '9999-12-31T23:59:59+08:00')
            else:
                hot['prev_close'] = available_kaipan_plates(history, prev, day + 'T09:25:00+08:00')
        for cut, clock in cuts:
            hot[cut] = available_kaipan_plates(live, day, day + 'T' + clock)
        today_hist = next ( (r for r in history if r.get('trade_date') == day), None)
        if today_hist:
            hot['15:00'] = parse_historical_cohorts(today_hist)['official_hot_plates'] if allow_retrospective else available_kaipan_plates([today_hist], day, day + 'T15:00:00+08:00')
        matching = next((r for r in history if r.get('trade_date') == prev), None)
        cohorts = parse_historical_cohorts(matching) if matching and allow_retrospective else None
        pit_themes = {symbol: theme for symbol in (cohorts or {}).get('official_streaks', {}) or {}
                      if (theme := tracker.get_theme_asof(symbol, day))} if tracker else {}
        if pit_themes:
            members = _apply_pit_themes(members, pit_themes)
        days[day] = {'snapshots': snapshots, 'members': members, 'prior_features': prior, 'kaipan': hot,
                     'prior_official_cohorts': cohorts, 'hot_members': members if allow_retrospective else hot_mapping(member_snapshot),
                     'prior_limit_up_themes': pit_themes}
    # The final calendar day's next-day auction is an outcome only.  Do not
    # skip missing dates and silently claim a later observation is D+1.
    next_day = (datetime.fromisoformat(dates[-1]) + timedelta(days=1)).date().isoformat()
    next_open = {}
    for row in ticks(next_day, '09:25:05'):
        try:
            stamp = datetime.fromisoformat(str(row.get('ts')))
        except ValueError:
            continue
        if stamp.date().isoformat() == next_day and stamp.time() <= time(9, 25, 5) and row.get('symbol'):
            next_open[str(row['symbol'])] = _tick(row)
    data = build_timeseries_dataset(days)
    # Close is used internally only to form the next day's cohorts, never a morning feature.
    for i, day in enumerate(data['intraday']):
        close = next((p for p in day['timepoints'] if p['time'] == '15:00'), None)
        day['timepoints'] = [p for p in day['timepoints'] if p['time'] != '15:00']
        previous = dates[i-1] if i else None
        hist = next((r for r in history if r.get('trade_date') == previous), None)
        if hist and (allow_retrospective or available_kaipan_plates([hist], previous, day['trade_date'] + 'T09:25:00+08:00') is not None):
            day['prior_kaipan_pools'] = {k: hist.get(k) for k in ('his_bans', 'his_zha', 'his_floor')}
        following = days[dates[i+1]]['snapshots'].get('09:25') if i+1 < len(dates) else next_open or None
        snapshots = days[day['trade_date']]['snapshots']
        morning, closing = snapshots.get('09:45', {}), snapshots.get('15:00', {})
        theme_outcomes = {}
        for theme, members in days[day['trade_date']]['members'].items():
            paired = [(pct(morning[s]), pct(closing[s])) for s in set(members) if s in morning and s in closing]
            paired = [(a, b) for a, b in paired if a is not None and b is not None]
            opens = [pct(following[s]) for s in set(members) if following and s in following]
            theme_outcomes[theme] = {'continuation_pp': mean([b-a for a, b in paired]),
                                     'continuation_n': len(paired), 'next_open_pct': mean(opens),
                                     'next_open_n': sum(v is not None for v in opens)}
        day['outcomes'] = {'close': close, 'next_open': following, 'theme_outcomes': theme_outcomes}
    data['meta'].update(provenance='RETROSPECTIVE_BACKFILL' if allow_retrospective else 'STRICT_CAPTURE_TIME',
                        source_dates={'first': dates[0], 'last': dates[-1]},
                        membership={'source': 'classic_static_csv', 'historical_availability': 'UNKNOWN'} if allow_retrospective else {})
    return data
