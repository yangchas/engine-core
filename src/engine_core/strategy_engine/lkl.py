"""Point-in-time daily context for the two dragon strategies."""
from math import isfinite

LKL_PERMITTED_PREFIXES = ('00', '60', '300', '301')


def is_lkl_permitted(symbol, name, monitored_symbols=()):
    return (isinstance(symbol, str) and symbol.startswith(LKL_PERMITTED_PREFIXES)
            and isinstance(name, str) and bool(name.strip()) and 'ST' not in name.upper()
            and '退' not in name and not name.upper().startswith(('N', 'C'))
            and symbol not in monitored_symbols)


def is_cyb_permitted(symbol, name, monitored_symbols=()):
    return (isinstance(symbol, str) and symbol.startswith(('300', '301'))
            and is_lkl_permitted(symbol, name, monitored_symbols))


def limit_pct_for_symbol(symbol):
    return 20 if symbol.startswith(('300', '301')) else 10


def _positive(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) and value > 0


def _valid(bar):
    return bool(bar) and not bar.get('suspended') and _positive(bar.get('close')) and _positive(bar.get('pre_close'))


def bar_is_lu(symbol, bar):
    return _valid(bar) and bar['close'] >= round(bar['pre_close'] * (1 + limit_pct_for_symbol(symbol) / 100) + 1e-9, 2) - .011


def bar_is_ld(symbol, bar):
    return _valid(bar) and bar['close'] <= round(bar['pre_close'] * (1 - limit_pct_for_symbol(symbol) / 100) + 1e-9, 2) + .011


def compute_lkl_context(bars, dates, names, monitored_symbols=()):
    """Compute context from ascending, completed trading dates supplied by the caller."""
    if any(a >= b for a, b in zip(dates, dates[1:])):
        raise ValueError('dates must be strictly increasing')
    monitored = set(monitored_symbols)
    streaks, maxima, counts = [], [], {}
    track = None
    for i, day in enumerate(dates):
        rows = {s: b for s, b in bars.get(day, {}).items() if is_lkl_permitted(s, names.get(s))}
        prev = streaks[-1] if streaks else {}
        current = {s: prev.get(s, 0) + 1 if bar_is_lu(s, b) else 0 for s, b in rows.items()}
        if i:
            prior_rows = bars.get(dates[i - 1], {})
            eligible = [s for s, lb in prev.items() if lb >= 4 and lb == maxima[-1]
                        and _valid(rows.get(s)) and not bar_is_lu(s, rows[s])]
            if eligible:
                def order(s):
                    amount = prior_rows[s].get('amount_yuan')
                    return (-prev[s], -(amount if _positive(amount) else 0), s)
                symbol = min(eligible, key=order)
                track = {'symbol': symbol, 'name': names[symbol], 'peak_lb': prev[symbol],
                         'broken_date': day, 'break_index': i}
        streaks.append(current)
        maxima.append(max(current.values(), default=0))
        for s, b in rows.items():
            if _valid(b):
                counts[s] = counts.get(s, 0) + 1
    last = bars.get(dates[-1], {}) if dates else {}
    maximum = maxima[-1] if maxima else 0
    result = {'mkt_max_lb_t1': maximum,
              'mkt_max_lb_t2': maxima[-2] if len(maxima) >= 2 else 0,
              'top_lb_count_t1': sum(v == maximum for v in streaks[-1].values()) if maximum else 0,
              'last_brk4_symbol': None, 'last_brk4_name': None, 'last_brk4_peak_lb': None,
              'last_brk4_broken_date': None, 'last_brk4_phase': 'NO_PRIOR',
              'height_vs_brk4_bucket': 'NO_PRIOR',
              'mkt_ge80_10d_cnt_t1': None, 'mkt_ge80_10d_symbols': None,
              'held_prev_close_lu': {s: bool(bar_is_lu(s, b)) for s, b in last.items()},
              'space_pre': [], 'break_pre': [], 'cyb_1b_pre': []}
    ret_10d_map = {}
    if track:
        for key in ('symbol', 'name', 'peak_lb', 'broken_date'):
            result['last_brk4_' + key] = track[key]
        result['height_vs_brk4_bucket'] = ('BELOW_PREV' if maximum < track['peak_lb'] else
                                           'ABOVE_PREV' if maximum > track['peak_lb'] else 'EQUAL_PREV')
        row = last.get(track['symbol'])
        if not _valid(row):
            phase = 'SUSPENDED'
        else:
            pct = row.get('pct_chg')
            if not isinstance(pct, (int, float)) or not isfinite(pct):
                pct = (row['close'] / row['pre_close'] - 1) * 100
            breaking = track['break_index'] == len(dates) - 1
            phase = (('BREAK_NUKE' if bar_is_ld(track['symbol'], row) or pct <= -5 else 'BREAK_MILD')
                     if breaking else ('A_KILL_BLEED' if bar_is_ld(track['symbol'], row) or pct <= -3 else 'STABILIZED_CLEAR'))
        result['last_brk4_phase'] = phase
    if len(dates) >= 11:
        earlier = bars.get(dates[-11], {})
        mines = []
        for s, row in last.items():
            old = earlier.get(s, {})
            if (is_lkl_permitted(s, names.get(s)) and _valid(row) and _positive(old.get('close'))
                    and all(s in bars.get(day, {}) for day in dates[-11:])):
                ret = (row['close'] / old['close'] - 1) * 100
                if all(_valid(bars.get(day, {}).get(s)) for day in dates[-11:]):
                    ret_10d_map[s] = ret
                if ret >= 80:
                    mines.append((s, names[s], ret))
        result['mkt_ge80_10d_symbols'] = sorted(mines)
        result['mkt_ge80_10d_cnt_t1'] = len(mines)
    if not dates:
        return result
    for s, row in last.items():
        if not is_lkl_permitted(s, names.get(s)) or not _valid(row) or counts.get(s, 0) < 10:
            continue
        lb1 = streaks[-1].get(s, 0)
        lb2 = streaks[-2].get(s, 0) if len(streaks) >= 2 else 0
        amount = row.get('amount_yuan')
        amt_yi = amount / 1e8 if _positive(amount) else 0.0
        limit_pct = limit_pct_for_symbol(s)
        pct = row.get('pct_chg')
        if not isinstance(pct, (int, float)) or not isfinite(pct):
            pct = (row['close'] / row['pre_close'] - 1) * 100
        item = {'symbol': s, 'name': names[s], 'limit_pct': limit_pct, 'lb_t1': lb1,
                'amt_t1_yi': amt_yi, 'pre_close_t': row['close'],
                'limit_up_t': round(row['close'] * (1 + limit_pct / 100) + 1e-9, 2),
                'pct_chg_t1': pct, 'in_key_monitoring': s in monitored,
                'ret_10d_t1': ret_10d_map.get(s)}
        if s in monitored:
            continue
        if is_cyb_permitted(s, names.get(s), monitored) and lb1 == 1 and amt_yi > 0:
            result['cyb_1b_pre'].append(item)
        if lb1 >= 3 and lb1 >= maximum - 1 and amt_yi > 5:
            result['space_pre'].append({**item, 'is_sole_top_t1': lb1 == maximum and result['top_lb_count_t1'] == 1})
        if lb2 >= 3 and lb2 >= result['mkt_max_lb_t2'] - 1 and lb1 == 0 and not bar_is_lu(s, row):
            result['break_pre'].append({**item, 'lb_t2': lb2})
    result['cyb_1b_pre'].sort(key=lambda c: (-c['amt_t1_yi'], c['symbol']))
    return result
