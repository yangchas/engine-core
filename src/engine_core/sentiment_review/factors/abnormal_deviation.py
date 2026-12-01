"""Close-to-close deviation research metrics, not exchange announcements.

Input: date -> symbol -> {'close': price}; dates are trading sessions in order.
Benchmarks map board ('main', 'growth', 'north') to date -> index close.
The proxy compounds equal-weight returns of names present on consecutive dates.
"""
from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class BoardRule:
    board: str
    abnormal_3d_pct: float
    sev_count_10d: int
    sev_10d_pos: float
    sev_10d_neg: float
    sev_30d_pos: float
    sev_30d_neg: float


_MAIN = BoardRule('main', 20, 4, 100, -50, 200, -70)
_GROWTH = BoardRule('growth', 30, 3, 100, -50, 200, -70)
_NORTH = BoardRule('north', 40, 3, 150, -60, 300, -75)


def board_rule_for_symbol(symbol):
    code = str(symbol).split('.')[0]
    if code.startswith(('300', '301', '302', '688', '689')):
        return _GROWTH
    if code.startswith(('00', '60')):
        return _MAIN
    if code.startswith(('8', '4', '92')):
        return _NORTH
    raise ValueError(f'unsupported symbol: {symbol}')


def _price(value):
    if isinstance(value, dict):
        value = value.get('close')
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) and value > 0 else None


def build_board_ew_proxy_index(bars_by_date):
    """Chain mean consecutive-session returns; missing links remain missing."""
    result = {rule.board: {} for rule in (_MAIN, _GROWTH, _NORTH)}
    dates = sorted(bars_by_date)
    for board, series in result.items():
        level = 100.0
        for i, day in enumerate(dates):
            if i == 0:
                series[day] = level
                continue
            previous = bars_by_date[dates[i-1]]
            returns = []
            for symbol, row in bars_by_date[day].items():
                try:
                    rule = board_rule_for_symbol(symbol)
                except ValueError:
                    continue
                a, b = _price(previous.get(symbol)), _price(row)
                if rule.board == board and a is not None and b is not None:
                    returns.append(b / a - 1)
            if not returns or level is None:
                level = None
            else:
                level *= 1 + sum(returns) / len(returns)
            series[day] = level
    return result


def compute_abnormal_deviation_series(bars_by_date, index_series=None):
    """Compute per-session factors without using future sessions.

    Missing required closes yield unknown results; unknown trigger history is
    retained because its reset anchor cannot safely be inferred later.
    """
    mode = 'official' if index_series is not None else 'board_ew_proxy'
    indices = index_series if index_series is not None else build_board_ew_proxy_index(bars_by_date)
    dates = sorted(bars_by_date)
    result = {}
    states = {}
    for i, day in enumerate(dates):
        rows = {}
        for symbol, bar in sorted(bars_by_date[day].items()):
            rule = board_rule_for_symbol(symbol)
            state = states.setdefault(symbol, {'reset': None, 'events': [], 'uncertain': False})
            benchmark = indices.get(rule.board, {})
            def deviation(k):
                if i < k:
                    return None
                old = dates[i-k]
                a, b = _price(bar), _price(bars_by_date[old].get(symbol))
                x, y = _price(benchmark.get(day)), _price(benchmark.get(old))
                return (a / b - 1) * 100 - (x / y - 1) * 100 if all(v is not None for v in (a, b, x, y)) else None
            pos = neg = False
            unknown = state['uncertain'] or _price(bar) is None or _price(benchmark.get(day)) is None
            if not state['uncertain']:
                for k in range(1, min(3, i) + 1):
                    if state['reset'] is not None and i-k < state['reset']:
                        continue
                    dev = deviation(k)
                    if dev is None:
                        unknown = True
                    elif dev >= rule.abnormal_3d_pct:
                        pos = True
                    elif dev <= -rule.abnormal_3d_pct:
                        neg = True
                if (pos or neg) and not unknown:
                    state['reset'] = i
                elif unknown:
                    state['uncertain'] = True
            if unknown:
                pos = neg = None
            state['events'].append((i, pos))
            recent = [v for j, v in state['events'] if j >= i-9]
            count = None if None in recent else sum(recent)
            d10, d30 = deviation(10), deviation(30)
            conditions = [count >= rule.sev_count_10d if count is not None else None,
                          d10 >= rule.sev_10d_pos if d10 is not None else (False if i < 10 else None),
                          d30 >= rule.sev_30d_pos if d30 is not None else (False if i < 30 else None)]
            severe = True if True in conditions else None if None in conditions else False
            rows[symbol] = {'board': rule.board, 'abn_pos_triggered': pos, 'abn_neg_triggered': neg,
                            'abn_pos_count_10d': count, 'dev_10d_pct': d10, 'dev_30d_pct': d30,
                            'sev_pos_triggered': severe,
                            'sev_pos_room_10d_pct': rule.sev_10d_pos - d10 if d10 is not None else None,
                            'sev_pos_room_30d_pct': rule.sev_30d_pos - d30 if d30 is not None else None}
        triggered = [s for s, row in rows.items() if row['sev_pos_triggered'] is True]
        unknown_count = sum(row['sev_pos_triggered'] is None for row in rows.values())
        alert = True if len(triggered) >= 3 else None if len(triggered) + unknown_count >= 3 else False
        result[day] = {'benchmark_mode': mode, 'symbols': rows, 'sev_pos_trigger_count': len(triggered),
                       'sev_pos_trigger_symbols': triggered, 'sev_pos_unknown_count': unknown_count,
                       'high_board_crowd_alert': alert}
    return result
