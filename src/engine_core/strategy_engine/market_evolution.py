"""Causal scoring and storage primitives for the market evolution ledger."""
from __future__ import annotations

import json
import math
from pathlib import Path

SCHEMA_VERSION = 1


def load_evolution_history(path):
    path = Path(path)
    if not path.exists():
        return []
    with path.open(encoding='utf-8') as stream:
        return [json.loads(line) for line in stream if line.strip()]



def compute_retail_sentiment_state(history_rows, trade_date):
    """Rank ledger-based proxies using only completed dates before trade_date.

    VolLevel is a hot-plate net-inflow proxy, not market turnover. Component
    midranks use earlier rolling observations, with equal-weight composites.
    """
    rows = sorted((r for r in history_rows if r.get('trade_date') and r['trade_date'] < trade_date),
                  key=lambda r: r['trade_date'])
    if len(rows) < 10 or len({r['trade_date'] for r in rows}) != len(rows):
        return 'INSUFFICIENT_HISTORY'
    def number(value):
        return isinstance(value, (int, float)) and math.isfinite(value)
    def window(end, key, size):
        values = [r.get(key) for r in rows[end-size+1:end+1]]
        return values if len(values) == size and all(number(v) for v in values) else None
    raw = []
    for i, row in enumerate(rows):
        d, c, b = window(i, 'eod_distress_score', 5), window(i, 'close_med', 3), window(i, 'eod_was_bull_trap', 5)
        y, w = window(i, 'y2bp_45', 5), window(i, 'ylu_withdraw_rate', 5)
        hp = row.get('hp_45_top5_net_yi')
        if not number(hp):
            hp = row.get('post45_hp_1500_top5_net_yi')
        raw.append((sum(d)/5 if d else None, -sum(c) if c else None, sum(b) if b else None,
                    sum(y)/5 if y else None, sum(w)/5 if w else None, hp if number(hp) else None))
    def ranks(i):
        def rank(k):
            value = raw[i][k]
            prior = [r[k] for r in raw[:i] if r[k] is not None]
            if value is None or not prior or (k == 5 and len(prior) + 1 < 10):
                return None
            return 100 * (sum(x < value for x in prior) + .5 * sum(x == value for x in prior)) / len(prior)
        x = [rank(k) for k in range(6)]
        fatigue = sum(x[:3])/3 if all(v is not None for v in x[:3]) else None
        relay = (x[3] + 100-x[4])/2 if x[3] is not None and x[4] is not None else None
        return x[5], relay, fatigue
    vol, relay, fatigue = ranks(len(rows)-1)
    pv, pr, pf = ranks(len(rows)-2)
    if relay is None or fatigue is None:
        return 'INSUFFICIENT_HISTORY'
    yesterday_euphoric = pr is not None and ((pr >= 60 and pv is not None and pv >= 70) or (pr >= 70 and pf is not None and pf < 20))
    if (relay >= 60 and ((vol is not None and vol >= 70) or yesterday_euphoric)) or (relay >= 70 and fatigue < 20):
        return 'EUPHORIA_BRAKE'
    return 'DESPAIR_BOOST' if fatigue >= 65 else 'NORMAL'

def save_evolution_history(path, records):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    def clean(value):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        if isinstance(value, dict):
            return {key: clean(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [clean(item) for item in value]
        return value
    payload = ''.join(json.dumps(clean(row), ensure_ascii=False, allow_nan=False) + '\n' for row in records)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(payload, encoding='utf-8')
    temporary.replace(path)
    return path


def _mean(values):
    values = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    return sum(values) / len(values) if values else None


def _scale(value, divisor):
    return value / divisor if value is not None else None


def compute_evolution_scores(records, *, macro_eod_temps=None):
    """Return scored copies in date order; every lag comes from a prior day."""
    rows = sorted((dict(row) for row in records), key=lambda row: row['trade_date'])
    if len({row['trade_date'] for row in rows}) != len(rows):
        raise ValueError('duplicate trade_date')
    streak = 0
    inertia = 'ROTATION_INERTIA'
    for i, row in enumerate(rows):
        p1 = rows[i - 1] if i else {}
        p2 = rows[i - 2] if i > 1 else {}
        hp, div, yh = (row.get(k) for k in ('hp_45_top5_net_yi', 'clean_div45', 'yhot_top3_45'))
        gate = hp is not None and hp >= 25.0 and div is not None and div < 3.5
        temp = (macro_eod_temps or {}).get(row.get('trade_date'))
        prev_temp = (macro_eod_temps or {}).get(p1.get('trade_date'))
        quadrant = ('QUAD_D_CASH' if (div is not None and div >= 3.5) or (hp is not None and hp < 25.0) else
                    'QUAD_A_MAIN_FLOW' if gate and (yh is None or yh <= 5.0) else
                    'QUAD_B_ROTATION' if gate else
                    'QUAD_C_ICE' if prev_temp is not None and prev_temp <= 25.0 else 'QUAD_D_CASH')
        row.update(regime_inertia_prev=inertia, router_gate45_pass=gate, router_quadrant=quadrant)
        if row.get('is_complete_eod') is not True:
            row.update(regime_inertia_next=None, regime_inertia_break='INTRADAY_PENDING')
        else:
            p1_ok = p1.get('is_complete_eod') is True
            close = row.get('close_up')
            prev_hp, prev_close, prev_div = (p1.get(k) for k in ('hp_45_top5_net_yi', 'close_up', 'clean_div45'))
            if (row.get('eod_was_bull_trap') == 1 or (div is not None and div >= 3.5) or
                (p1_ok and hp is not None and hp < 25.0 and close is not None and close < 35.0 and
                 prev_hp is not None and prev_hp < 25.0 and prev_close is not None and prev_close < 35.0)):
                inertia, reason = 'RETREAT_INERTIA', 'DOWN_BREAK'
            elif inertia == 'RETREAT_INERTIA' and ((temp is not None and temp <= 25.0) or
                 (close is not None and close >= 70.0 and row.get('y_intraday_45_c') is not None and row['y_intraday_45_c'] >= 2.0)):
                inertia, reason = 'ROTATION_INERTIA', 'UP_ICEBREAK'
            elif (inertia == 'ROTATION_INERTIA' and p1_ok and hp is not None and hp >= 25.0 and
                  div is not None and div < 3.5 and row.get('eod_was_bull_trap') == 0 and
                  prev_hp is not None and prev_hp >= 25.0 and prev_div is not None and prev_div < 3.5 and
                  p1.get('eod_was_bull_trap') == 0):
                inertia, reason = 'MAIN_UP_INERTIA', 'UP_MAIN'
            else:
                reason = 'HOLD'
            row.update(regime_inertia_next=inertia, regime_inertia_break=reason)
        def eod(previous, key):
            return previous.get(key) if previous.get('is_complete_eod') is True else None
        w1, w2 = p1.get('ylu_withdraw_rate'), p2.get('ylu_withdraw_rate')
        a1, a2 = eod(p1, 'y_intraday_45_c'), eod(p2, 'y_intraday_45_c')
        d1, d2 = eod(p1, 'eod_distress_score'), eod(p2, 'eod_distress_score')
        b1, b2 = eod(p1, 'eod_was_bull_trap'), eod(p2, 'eod_was_bull_trap')
        if d1 is None:
            streak = 0
            observed_streak = None
        else:
            streak = streak + 1 if d1 >= .52 or (d2 is not None and d1 > d2 + .03 and d1 >= .42) else 0
            observed_streak = streak
        trap = (bool(b1 or b2) if b1 is not None and (b2 is not None or not p2) else
                True if b1 is True or b2 is True or b1 == 1 or b2 == 1 else None)
        row.update(prev1_wdr=w1, wdr_2d_mean=_mean((w1, w2)), prev1_aft_ret=a1,
                   aft_bleed_2d_sum=a1 + a2 if a1 is not None and a2 is not None else None,
                   prev1_distress=d1, prev2_distress=d2,
                   distress_delta_1d=d1 - d2 if d1 is not None and d2 is not None else None,
                   distress_worsening_streak=observed_streak, prev1_was_bull_trap=b1,
                   prev2d_had_bull_trap=trap)
        axis1 = _mean((d1, float(trap) if trap is not None else None, _scale(row.get('pain_prev1'), 80))) if d1 is not None else None
        axis2 = _mean((_scale(row.get('y2bp_45'), -5), _scale(row.get('yhot_top3_45'), -5), _scale(row.get('hi3b_last60s_drop_cnt'), 2)))
        axis3 = _mean((_scale(row.get('rebound_trough_to_45'), 30), _scale(row.get('pry_open_ld_to_45'), 6), row.get('clean_dump_bounce_rate'), _scale(row.get('hp_45_top5_net_yi'), 60)))
        clearing = _mean((axis1, axis2, axis3)) if axis1 is not None and axis2 is not None else None
        risk = _mean((_scale(row.get('ylu_withdraw_rate'), 100), _scale(row.get('fade_35peak_to_45'), -25), _scale(row.get('clean_div45'), 3.5), _scale(row.get('yhot_top3_45'), 5)))
        div, hot, flow = row.get('clean_div45'), row.get('yhot_top3_45'), row.get('hp_45_top5_net_yi')
        alert = ('DIV45_BLEED' if div is not None and div >= 3.5 else
                 'OLD_HOT_CLIMAX' if hot is not None and hot > 5 else
                 'WEAK_FLOW_CAUTION' if flow is not None and flow < 25 else
                 'CAPITULATION_CLEARING' if clearing is not None and clearing >= .45 else 'NORMAL')
        row.update(axis1_prior_exhaustion=axis1, axis2_old_surrender=axis2,
                   axis3_intraday_reflow=axis3, clearing_score=clearing,
                   bulltrap_risk_score=risk, evolution_alert=alert)
        ld_pry, ld_rat, yld = (row.get(k) for k in ('core_ld_pry_w', 'ld_peak_pry_ratio', 'yld_45'))
        dump_vn = row.get('active_dump_impulse_volnorm')
        med_vals = [row.get('med' + k) for k in ('31', '33', '35', '38') if row.get('med' + k) is not None]
        med_rebound = row['med45'] - min(med_vals) if med_vals and row.get('med45') is not None else None
        row['extreme_radar_tag'] = (
            'BOT_CLEAR' if ld_pry is not None and ld_pry >= .30 and ld_rat is not None and ld_rat >= .30 and yld is not None and yld > -2.5 else
            'FAKE_BOT' if yld is not None and yld <= -5 and ((ld_pry is not None and ld_pry >= .30) or (ld_rat is not None and ld_rat >= .30) or (med_rebound is not None and med_rebound >= .50)) else
            'TOP_DUMP_EXTREME' if dump_vn is not None and dump_vn <= -.55 else 'NONE')
        for key in ('wdr_2d_mean', 'aft_bleed_2d_sum', 'distress_delta_1d',
                    'axis1_prior_exhaustion', 'axis2_old_surrender', 'axis3_intraday_reflow',
                    'clearing_score', 'bulltrap_risk_score'):
            if row[key] is not None:
                row[key] = round(row[key], 4)
    return rows


def compute_style_shift_radar(history_rows, trade_date):
    """Compare available observations in the last 5 and 20 dated rows."""
    from statistics import mean, median

    rows = sorted((r for r in history_rows if r['trade_date'] <= trade_date),
                  key=lambda r: r['trade_date'])
    if not rows:
        return {}

    def finite(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

    def summarize(window):
        def values(key):
            return [r[key] for r in window if finite(r.get(key))]
        def average(key):
            items = values(key)
            return mean(items) if items else None
        flows = sorted(values('hp_45_top5_net_yi'))
        position = (len(flows) - 1) * .25
        lo = math.floor(position)
        p25 = flows[lo] + (flows[math.ceil(position)] - flows[lo]) * (position - lo) if flows else None
        return {'days': len(window), 'ylu_withdraw_rate': average('ylu_withdraw_rate'),
                'hp_45_top5_net_yi_median': median(flows) if flows else None,
                'hp_45_top5_net_yi_p25': p25, 'clean_div45': average('clean_div45'),
                'washout_v_rate': None, 'eod_distress_score': average('eod_distress_score')}

    short, baseline = summarize(rows[-5:]), summarize(rows[-20:])
    tags = []
    for key, name in (('ylu_withdraw_rate', '撤单'), ('hp_45_top5_net_yi_median', '热板净流'),
                      ('clean_div45', '净背离'), ('eod_distress_score', '恶化度')):
        a, b = short[key], baseline[key]
        if a is not None and b is not None and a != b:
            tags.append(name + ('升' if a > b else '降'))
    return {'5d': short, '20d': baseline, 'tags': tags}


def latest_evolution_summary(path, trade_date, window=5):
    """Summarize the most recent observations no later than trade_date."""
    if window <= 0:
        return None
    history = sorted(
        (row for row in load_evolution_history(path) if row['trade_date'] <= trade_date),
        key=lambda row: row['trade_date'],
    )
    recent = history[-window:]
    if not recent:
        return None
    latest = recent[-1]
    clearing = latest.get('clearing_score')
    surrender = latest.get('axis2_old_surrender')
    if (clearing is not None and clearing >= .45) or (surrender is not None and surrender >= .25):
        bias = 'BULLISH_CLEAR'
    elif latest.get('evolution_alert') in ('DIV45_BLEED', 'OLD_HOT_CLIMAX'):
        bias = 'CAUTION_OVERHEAT'
    else:
        bias = 'NEUTRAL'
    return {'latest': latest, 'recent': recent, 'next_day_bias': bias,
            'style_shift_radar': compute_style_shift_radar(history, trade_date)}


def _add_extreme_radar(cur, day, rec, bars, bar_days, prev_day, groups, clean, snap, names, seasoned, limit, ret):
    """Compute optional, point-in-time diagnostics without affecting the ledger."""
    from statistics import median
    keys = ('mkt_roll20_amp', 'ld_peak_pry_ratio', 'core_ld_pry_w', 'core_lu_crack_w',
            'core_deep_cnt', 'core_pry_cnt', 'core_high_cnt', 'core_crack_cnt',
            'active_dump_impulse', 'active_dump_impulse_volnorm')
    missing = {key: None for key in keys}
    rec.update(missing, extreme_radar_hits=[])
    try:
        if not prev_day:
            return
        prior = bars[prev_day]
        ranked = lambda syms, count: sorted((s for s in syms if s in prior and seasoned(s) and prior[s]['amount'] is not None),
                                             key=lambda s: (-prior[s]['amount'], s))[:count]
        core = set(ranked(prior, 30)) | groups['y3bp'] | set(ranked(groups['ybrk'], 10))
        candidates = sorted(core | {s for s, _, _ in clean[:50]})
        if not candidates:
            return
        if any(len(s) != 6 or not s.isascii() or not s.isdigit() for s in candidates):
            return
        syms = ','.join("'" + s + "'" for s in candidates)
        cur.execute(f"SELECT symbol,px_milli,pc_milli,amt_yuan,bv1,av1 FROM market_data1.stock_tick_v2 WHERE ts >= '{day} 09:30:00' AND ts <= '{day} 09:45:00' AND symbol IN ({syms}) ORDER BY ts")
        paths = {}
        for sym, px, pc, amt, bv, av in cur.fetchall():
            s = str(sym).zfill(6)
            tick = dict(px_milli=px, pc_milli=pc, amt_yuan=amt, bv1=bv, av1=av)
            p = ret(tick)
            if p is None:
                continue
            if s not in paths:
                paths[s] = [p, p, 0, tick]
            path = paths[s]
            path[0], path[1] = min(path[0], p), max(path[1], p)
            if p <= -limit(s) * 98.5:
                if bv is None:
                    path[2] = None
                elif bv == 0 and path[2] is not None:
                    path[2] += 1
            path[3] = tick
        if not paths:
            return
        daily_medians = []
        for d in [d for d in bar_days if d < day][-20:]:
            amps = [(b['high'] - b['low']) / b['pc'] * 100 for s, b in bars[d].items()
                    if seasoned(s) and b['high'] is not None and b['low'] is not None and b['pc'] > 0]
            if amps:
                daily_medians.append(median(amps))
        amp = median(daily_medians) if len(daily_medians) >= 5 else None
        peak, ld45 = rec.get('peak_ld_35_38'), rec.get('ld45')
        ratio = round(max(0., peak - ld45) / max(peak, 5), 4) if peak is not None and ld45 is not None else None
        info = {}
        for s, (low, high, sealed, last) in paths.items():
            end = snap.get(s) or last
            p, amt = ret(end), end.get('amt_yuan')
            if p is None or amt is None or amt < 0:
                continue
            info[s] = dict(symbol=s, low=low, high=high, sealed=sealed, p=p, amt=amt,
                           bv=end.get('bv1'), av=end.get('av1'))
        if not info:
            return
        deep = [x for s, x in info.items() if s in core and x['low'] <= -8.5]
        pry = [x for x in deep if (x['p'] > -limit(x['symbol']) * 98.5 or (x['bv'] is not None and x['bv'] != 0)) and x['p'] - x['low'] >= 2.5]
        high = [x for s, x in info.items() if s in core and x['high'] >= 8.5]
        crack = [x for x in high if (x['p'] < limit(x['symbol']) * 98.5 or (x['av'] is not None and x['av'] != 0)) and x['p'] - x['high'] <= -2.5]
        def weighted(part, whole):
            total = sum(x['amt'] for x in whole)
            return round(sum(x['amt'] for x in part) / total, 4) if total > 0 else 0.0 if not whole else None
        active = [info[s] for s, _, _ in clean[:50] if s in info]
        total = sum(x['amt'] for x in active)
        dump = sum(x['amt'] * min(0., x['p'] - x['high']) for x in active) / total if total > 0 else None
        def hit_name(x):
            name = str(names.get(x['symbol']) or '').strip()
            return name if name and '未知' not in name else x['symbol']
        hits = sorted(pry, key=lambda x: (-x['amt'], x['symbol']))[:3]
        if hits:
            hits = [f"{hit_name(x)}({x['low']:+.1f}%→{x['p']:+.1f}%{' 零封死' if x['sealed'] == 0 and x['low'] <= -9.5 else ''})" for x in hits]
        else:
            pool = {x['symbol']: x for x in active + crack if x['p'] - x['high'] <= -3.0}
            ordered = sorted(pool.values(), key=lambda x: (-x['amt'] * abs(x['p'] - x['high']), x['symbol']))[:3]
            hits = [f"{hit_name(x)}({x['high']:+.1f}%→{x['p']:+.1f}%)" for x in ordered]
        rec.update(mkt_roll20_amp=round(amp, 4) if amp is not None else None, ld_peak_pry_ratio=ratio,
                   core_ld_pry_w=weighted(pry, deep), core_lu_crack_w=weighted(crack, high),
                   core_deep_cnt=len(deep), core_pry_cnt=len(pry), core_high_cnt=len(high), core_crack_cnt=len(crack),
                   active_dump_impulse=round(dump, 4) if dump is not None else None,
                   active_dump_impulse_volnorm=round(dump / amp, 4) if dump is not None and amp is not None and amp > 0 else None,
                   extreme_radar_hits=hits)
    except Exception:
        rec.update(missing, extreme_radar_hits=[])


def update_market_evolution_history(td_config, out_path, trade_date=None, *, intraday_only=False, sync_all=False, force=False):
    """Refresh requested dates without discarding archived history."""
    if not td_config or not Path(str(td_config)).exists():
        return None
    from collections import defaultdict
    from functools import lru_cache
    from datetime import date, timedelta
    from statistics import median
    import taos
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    from engine_core.strategy_engine import adapters

    by_date = {row['trade_date']: row for row in load_evolution_history(out_path)}
    day = trade_date or date.today().isoformat()
    date.fromisoformat(day)
    if not sync_all and not force and by_date.get(day, {}).get('is_complete_eod'):
        if 'regime_inertia_prev' not in by_date[day]:
            macro_path = Path(out_path).parent / 'macro_regime_history.jsonl'
            macro_temps = {row['trade_date']: row.get('eod_temp') for row in load_evolution_history(macro_path)}
            scored = compute_evolution_scores(list(by_date.values()), macro_eod_temps=macro_temps)
            save_evolution_history(out_path, scored)
            return next(row for row in scored if row['trade_date'] == day)
        return by_date[day]
    reader = TDReader(config=str(td_config))
    conn = taos.connect(**reader.connect_options)
    try:
        cur = conn.cursor()
        try:
            if sync_all:
                cur.execute('SELECT DISTINCT trade_date FROM market_data1.auction_snapshot_v2 ORDER BY trade_date')
                days = []
                for (value,) in cur.fetchall():
                    text = str(value)[:10]
                    if '-' not in text:
                        text = f'{text[:4]}-{text[4:6]}-{text[6:8]}'
                    date.fromisoformat(text)
                    if force or not by_date.get(text, {}).get('is_complete_eod'):
                        days.append(text)
            else:
                days = [day]
            if not days:
                return by_date[max(by_date)] if by_date else None
            start = (date.fromisoformat(min(days)) - timedelta(days=105)).isoformat()
            end = max(days)
            cur.execute(f"SELECT ts,symbol,open,high,low,close,pre_close,amount_yuan FROM core_data.daily_kline_v1 WHERE ts >= '{start} 00:00:00' AND ts <= '{end} 23:59:59' ORDER BY ts")
            bars, dates_by_symbol = defaultdict(dict), defaultdict(set)
            for ts, sym, op, hi, lo, close, pc, amount in cur.fetchall():
                if close is None or pc is None or close <= 0 or pc <= 0:
                    continue
                d, s = str(ts)[:10], str(sym).zfill(6)
                bars[d][s] = dict(open=op, high=hi, low=lo, close=close, pc=pc, amount=amount)
                dates_by_symbol[s].add(d)
            bar_days = sorted(bars)
            for day in days:
                names, name_source = adapters._live_names(reader, f'{day}T08:55:00+08:00')
                lo = (date.fromisoformat(day) - timedelta(days=90)).isoformat()
                @lru_cache(maxsize=None)
                def seasoned(s):
                    name = str(names.get(s, '')).strip().upper()
                    return (not s.startswith(('8', '4', '92')) and 'ST' not in name and '退' not in name
                            and not name.startswith(('N', 'C'))
                            and sum(lo <= d < day for d in dates_by_symbol.get(s, ())) >= 5)
                def limit(s):
                    return .2 if s.startswith(('30', '68')) else .1
                def ret(row):
                    if not row:
                        return None
                    px, pc = row.get('px_milli'), row.get('pc_milli')
                    return (px / pc - 1) * 100 if px is not None and pc is not None and px > 0 and pc > 0 else None
                def avg(values):
                    return _mean(values)
                def rounded(value, places=3):
                    return round(value, places) if value is not None else None
                def diff(a, b):
                    return a - b if a is not None and b is not None else None
                lu, brk, ld, streak = {}, {}, {}, {}
                prev_day = next((d for d in reversed(bar_days) if d < day), None)
                for d in (value for value in (prev_day, day) if value in bars):
                    lu[d], brk[d], ld[d] = set(), set(), set()
                    for s, b in bars[d].items():
                        if s.startswith(('8', '4', '92')) or 'ST' in str(names.get(s, '')).upper():
                            continue
                        upper = round(b['pc'] * (1 + limit(s)), 2)
                        lower = round(b['pc'] * (1 - limit(s)), 2)
                        if b['close'] >= upper - .011:
                            lu[d].add(s)
                        else:
                            if b['high'] is not None and b['high'] >= upper - .011:
                                brk[d].add(s)
                            if b['close'] <= lower + .011:
                                ld[d].add(s)
                if prev_day:
                    streak[prev_day] = {s: 1 for s in lu[prev_day]}
                    candidates = set(lu[prev_day])
                    for d in reversed([d for d in bar_days if d < prev_day]):
                        candidates = {s for s in candidates if s in bars[d] and
                                      bars[d][s]['close'] >= round(bars[d][s]['pc'] * (1 + limit(s)), 2) - .011}
                        if not candidates:
                            break
                        for s in candidates:
                            streak[prev_day][s] += 1
                groups = {key: {s for s in source.get(prev_day, set()) if seasoned(s)}
                          for key, source in [('ylu', lu), ('ybrk', brk), ('yld', ld)]}
                groups['y2bp'] = {s for s, n in streak.get(prev_day, {}).items() if n >= 2 and seasoned(s)}
                groups['y3bp'] = {s for s, n in streak.get(prev_day, {}).items() if n >= 3 and seasoned(s)}
                cur.execute(f"SELECT auction_tag,symbol,px_milli,chg_bp,match_amt_yuan,rest_bid_amt_yuan,rest_ask_amt_yuan FROM market_data1.auction_snapshot_v2 WHERE ts >= '{day} 09:00:00' AND ts <= '{day} 09:26:00'")
                auction = defaultdict(dict)
                for tag, sym, px, chg, match, bid, ask in cur.fetchall():
                    auction[str(tag)][str(sym).zfill(6)] = dict(ret=chg / 100 if px is not None and px > 0 and chg is not None else None, match=match, bid=bid, ask=ask)
                slices = {t: auction.get(next((key for key in sorted(auction) if t in key), ''), {}) for t in ('20', '24', '25')}
                rec = dict(schema_version=SCHEMA_VERSION, trade_date=day, prev_date=prev_day, name_source=name_source)
                for t, rows in slices.items():
                    vals = [v['ret'] for s, v in rows.items() if seasoned(s) and v['ret'] is not None]
                    rec['up' + t] = rounded(100 * sum(v > .001 for v in vals) / len(vals), 2) if vals else None
                    rec['med' + t] = rounded(median(vals)) if vals else None
                    rec['ylu_ret' + t] = rounded(avg(rows[s]['ret'] for s in groups['ylu'] if s in rows))
                for field, t, col, predicate in [('seal24_yi', '24', 'bid', lambda s, v: v >= limit(s) * 98.5), ('nuke24_yi', '24', 'ask', lambda s, v: v <= -limit(s) * 98.5), ('match25_yi', '25', 'match', lambda s, v: True)]:
                    values = [v[col] for s, v in slices[t].items() if seasoned(s) and v['ret'] is not None and predicate(s, v['ret']) and v[col] is not None]
                    rec[field] = rounded(sum(values) / 1e8) if values else None
                deltas = [slices['25'][s]['ret'] - slices['20'][s]['ret'] for s in groups['ylu'] if s in slices['20'] and s in slices['25'] and slices['20'][s]['ret'] is not None and slices['25'][s]['ret'] is not None]
                rec.update(ylu_cnt=len(groups['ylu']) if prev_day else None, ylu_withdraw_rate=rounded(100 * sum(v <= -3 for v in deltas) / len(deltas), 2) if deltas else None, ylu_rush_cnt=sum(v >= 2 for v in deltas) if deltas else None)
                high_deltas = [slices['25'][s]['ret'] - slices['24'][s]['ret'] for s in groups['y3bp'] if s in slices['24'] and s in slices['25'] and slices['24'][s]['ret'] is not None and slices['25'][s]['ret'] is not None]
                rec['hi3b_last60s_drop_cnt'] = sum(v <= -5 for v in high_deltas) if high_deltas else None
                cuts = ('09:30:10','09:31:00','09:32:00','09:33:00','09:35:00','09:38:00','09:45:00','09:45:30')
                snaps = {c: adapters._ticks(reader, day, c) for c in cuts}
                raw = [(s, ret(r), r.get('amt_yuan')) for s, r in snaps[cuts[6]].items() if not s.startswith(('8','4','92')) and 'ST' not in str(names.get(s, '')).upper() and '退' not in str(names.get(s, '')) and ret(r) is not None and r.get('amt_yuan') is not None]
                raw.sort(key=lambda x: (-x[2], x[0]))
                clean = [x for x in raw if seasoned(x[0])]
                def divergence(pool):
                    return rounded(avg(x[1] for x in pool[:50]) - median(x[1] for x in pool), 4) if pool else None
                rec.update(raw_div45=divergence(raw), clean_div45=divergence(clean), excluded_top50_ipos=[s for s, _, _ in raw[:50] if not seasoned(s)], seasoned_cnt=len(clean))
                totals = {}
                for idx, label in [(0, '30'), (1, '31'), (2, '32'), (3, '33'), (4, '35'), (5, '38'), (7, '45')]:
                    rows = [(s, r, ret(r)) for s, r in snaps[cuts[idx]].items() if seasoned(s) and ret(r) is not None]
                    vals = [v for _, _, v in rows]
                    rec['up'+label] = rounded(100 * sum(v > .001 for v in vals) / len(vals), 2) if vals else None
                    rec['med'+label] = rounded(median(vals)) if vals else None
                    amounts = [r['amt_yuan'] for _, r, _ in rows if r.get('amt_yuan') is not None]
                    totals[label] = sum(amounts) if amounts else None
                    if label in ('35','38','45'):
                        for side, book, sign in [('lu','av1',1), ('ld','bv1',-1)]:
                            valid = [(s, r, v) for s, r, v in rows if r.get(book) is not None]
                            rec[side+label] = sum(sign*v >= limit(s)*98.5 and r[book] == 0 for s, r, v in valid) if valid else None
                ups = [rec['up'+x] for x in ('31','33','35') if rec['up'+x] is not None]
                troughs = [rec['up'+x] for x in ('31','33','35','38') if rec['up'+x] is not None]
                rec['peak_up_31_35'] = max(ups) if ups else None
                rec['trough_up_31_38'] = min(troughs) if troughs else None
                rec['fade_35peak_to_45'] = rounded(diff(rec['up45'], rec['peak_up_31_35']), 2)
                rec['rebound_trough_to_45'] = rounded(diff(rec['up45'], rec['trough_up_31_38']), 2)
                downs = [rec['ld'+x] for x in ('35','38') if rec['ld'+x] is not None]
                rec['peak_ld_35_38'] = max(downs) if downs else None
                rec['pry_open_ld_to_45'] = diff(rec['peak_ld_35_38'], rec['ld45'])
                _add_extreme_radar(cur, day, rec, bars, bar_days, prev_day, groups,
                                   clean, snaps[cuts[6]], names, seasoned, limit, ret)
                early, late = diff(totals['32'], totals['30']), diff(totals['35'], totals['33'])
                rec['vol_slope_3335_vs_3032'] = rounded(max(0, late) / early, 4) if early is not None and early > 0 and late is not None else None
                surge, dumps = [], []
                for s in snaps[cuts[7]].keys() & snaps[cuts[0]].keys() & snaps[cuts[4]].keys():
                    if not seasoned(s): continue
                    a, b, c = (snaps[cuts[i]][s] for i in (0,4,7))
                    p, q, r = ret(a), ret(b), ret(c)
                    if None in (p,q,r,a.get('amt_yuan'),b.get('amt_yuan')): continue
                    amount = max(0, b['amt_yuan'] - a['amt_yuan']) / 1e8
                    if amount >= .5 and q-p > 1.5: surge.append((amount*(q-p), r-q))
                    if amount >= .5 and q-p < -1.5: dumps.append((amount*(p-q), r-q))
                for key, cohort, strict in [('clean_buy_cont_rate',surge,False),('clean_dump_bounce_rate',dumps,True)]:
                    cohort = sorted(cohort, reverse=True)[:10]
                    rec[key] = rounded(sum(v > 0 if strict else v >= 0 for _, v in cohort) / len(cohort)) if cohort else None
                cur.execute(f"SELECT symbol,theme FROM core_data.limit_up_detail_v1 WHERE ts >= '{prev_day or day} 00:00:00' AND ts <= '{prev_day or day} 23:59:59'")
                themes = defaultdict(list)
                for sym, theme in cur.fetchall():
                    s = str(sym).zfill(6)
                    if s in groups['ylu'] and theme:
                        themes[str(theme).split('+')[0].split('(')[0].strip()].append(s)
                groups['yhot_top3'] = {s for _, group in sorted(themes.items(), key=lambda x: (-len(x[1]), x[0]))[:3] for s in group}
                groups['ybrk_top5'] = set(sorted((s for s in groups['ybrk'] if bars[prev_day][s]['amount'] is not None), key=lambda s: (-bars[prev_day][s]['amount'], s))[:5]) if prev_day else set()
                for group in ('y2bp','yhot_top3','ybrk_top5','yld'):
                    rec[group+'_45'] = rounded(avg(ret(snaps[cuts[7]].get(s)) for s in groups[group]))
                rec['ybrk_cnt'] = len(groups['ybrk']) if prev_day else None
                rec['yld_cnt'] = len(groups['yld']) if prev_day else None
                rec['pain_prev1'] = rec['ybrk_cnt'] + rec['yld_cnt'] if prev_day else None
                frames = adapters._load_hot_plate_frames(reader, day, required_labels=('t28','t45'))
                windows = {'28':('09:25:00','09:29:00'), '35':('09:33:00','09:36:00'), '45':('09:40:00','09:45:40')}
                if not intraday_only:
                    windows.update({'1125':('11:15:00','11:35:00'), '1330':('13:20:00','13:45:00'), '1500':('14:55:00','15:35:00')})
                for label, (begin, finish) in windows.items():
                    matching = [(str(rows[0].get('available_at','')), key, rows) for key, rows in frames if str(rows[0].get('available_at',''))[:10] == day and begin <= str(rows[0].get('available_at',''))[11:19] <= finish and (label == '1500' or str(rows[0].get('source_max', rows[0].get('response_max', ''))) != '1500')]
                    value = None
                    if matching:
                        _, key, rows = max(matching, key=lambda x: (x[0], x[1]))
                        excluded = set('801351 801366 801522 801574 801740 801751 801306 801573 801572 801310 801743 801450 801033 801631 801530 801862 801856 801314 801082'.split())
                        noise = ('ST','增长','预增','亏损','次新','国有','专精','科创','破净','股息','中字头','昨日','百元','融资','融券','深股通','沪股通','MSCI','标普','富时','转债','基金','机构','同花顺')
                        nets, seen = [], set()
                        for row in rows:
                            fields = row.get('raw_fields')
                            if not fields or len(fields) < 7:
                                continue
                            code, name = str(fields[0]), str(fields[1])
                            if code in seen or code in excluded or name.endswith(('省','市','区','板块')) or any(word in name for word in noise):
                                continue
                            seen.add(code)
                            if fields[6] is not None:
                                nets.append(float(fields[6]) / 1e8)
                        nets.sort(reverse=True)
                        value = rounded(sum(nets[:5])) if nets else None
                    rec[('hp_' if label in ('28','35','45') else 'post45_hp_')+label+'_top5_net_yi'] = value
                rec['hp_dnet_28_to_45_yi'] = rounded(diff(rec['hp_45_top5_net_yi'], rec['hp_28_top5_net_yi']))
                for key in ('close_up','close_med','close_lu','close_brk','close_ld','eod_morning_to_close_drop','eod_trough_to_close_rebound','eod_distress_score','eod_was_bull_trap','y_intraday_45_c'):
                    rec[key] = None
                rec['is_complete_eod'] = not intraday_only and len(bars.get(day, {})) >= 4000
                if rec['is_complete_eod']:
                    today = {s:b for s,b in bars[day].items() if seasoned(s)}
                    vals = [(b['close']/b['pc']-1)*100 for b in today.values()]
                    rec['close_up'] = rounded(100*sum(v > .001 for v in vals)/len(vals), 2) if vals else None
                    rec['close_med'] = rounded(median(vals)) if vals else None
                    for key, source in [('close_lu',lu),('close_brk',brk),('close_ld',ld)]:
                        rec[key] = sum(seasoned(s) for s in source[day])
                    changes = [(b['close']/(snaps[cuts[7]][s]['px_milli']/1000)-1)*100 for s,b in today.items() if s in snaps[cuts[7]] and snaps[cuts[7]][s].get('px_milli') is not None and snaps[cuts[7]][s]['px_milli'] > 0]
                    rec['y_intraday_45_c'] = rounded(avg(changes), 4)
                    morning = [rec['up'+x] for x in ('31','33','35','45') if rec['up'+x] is not None]
                    all_ups = [rec['up'+x] for x in ('31','33','35','38','45') if rec['up'+x] is not None]
                    drop = diff(max(morning), rec['close_up']) if morning else None
                    rec['eod_morning_to_close_drop'] = rounded(drop, 2)
                    rec['eod_trough_to_close_rebound'] = rounded(diff(rec['close_up'], min(all_ups)), 2) if all_ups else None
                    rec['eod_distress_score'] = rounded(avg((_scale(rec['ylu_withdraw_rate'],100), max(0,drop)/40 if drop is not None else None, (rec['close_ld']+rec['close_brk'])/80 if rec['close_ld'] is not None and rec['close_brk'] is not None else None)), 4)
                    if morning and rec['close_up'] is not None:
                        if max(morning) < 50:
                            rec['eod_was_bull_trap'] = 0
                        elif drop >= 18:
                            rec['eod_was_bull_trap'] = 1
                        elif rec['y_intraday_45_c'] is not None and rec['close_ld'] is not None and rec['close_brk'] is not None:
                            rec['eod_was_bull_trap'] = int(rec['y_intraday_45_c'] <= -1 and rec['close_ld'] + rec['close_brk'] >= 40)
                by_date[day] = rec
        finally:
            cur.close()
    finally:
        conn.close()
    macro_path = Path(out_path).parent / 'macro_regime_history.jsonl'
    macro_temps = {row['trade_date']: row.get('eod_temp') for row in load_evolution_history(macro_path)}
    scored = compute_evolution_scores(list(by_date.values()), macro_eod_temps=macro_temps)
    save_evolution_history(out_path, scored)
    return next((row for row in scored if row['trade_date'] == (max(by_date) if sync_all else day)), None)
