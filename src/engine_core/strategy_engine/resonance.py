"""Prior-session resonance associations and next-session auction selection."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from .contracts import SelectionResult
from .selector import _auction_result, _auction_universe, _number
from engine_core.sentiment_review.adapters.kaipan_cache import parse_historical_cohorts


def _rows(record):
    streaks = parse_historical_cohorts(record)['official_streaks'] if record else None
    if streaks is None:
        return None
    result = {}
    for tier in range(1, 6):
        for row in record['his_bans'][str(tier)]['data']['info'][0]:
            if isinstance(row, list) and len(row) > 15 and isinstance(row[0], str):
                theme = str(row[5] or '').replace('、', ',').split(',')[0].strip()
                result[row[0]] = {'symbol': row[0], 'name': row[1], 'theme': theme,
                                  'streak': streaks.get(row[0])}
    return result


def _limit_up(bar):
    try:
        close, pre = Decimal(str(bar['close'])), Decimal(str(bar['pre_close']))
        if not close.is_finite() or not pre.is_finite() or close <= 0 or pre <= 0:
            return None
        return close >= (pre * Decimal('1.10')).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    except (KeyError, InvalidOperation, TypeError):
        return None


def _open(bar):
    op, pre = bar.get('open'), bar.get('pre_close')
    return op / pre - 1 if _number(op) and _number(pre) and op > 0 and pre > 0 else None


def build_resonance_candidates(bars, dates, cache, auction, include_theme_followers=False):
    """Build T associations from observations available before T+1; dates end at T."""
    if len(dates) < 7 or not cache:
        return []
    records = {r['trade_date']: r for r in cache if r.get('trade_date')}
    t, prior = dates[-1], dates[-2]
    today, previous = _rows(records.get(t)), _rows(records.get(prior))
    if today is None or previous is None:
        return []
    eligible = {s: r for s, r in previous.items() if _auction_universe(r, ('00', '60')) and isinstance(r['streak'], int)}
    associated = {}
    for leader, info in sorted(eligible.items()):
        k, theme = info['streak'], info['theme']
        if k < 2 or not theme or len(dates) <= k or any(r['theme'] == theme and r['streak'] > k for r in eligible.values()):
            continue
        bar = bars[t].get(leader, {})
        opening = _open(bar)
        if _limit_up(bar) is not True or opening is None:
            continue
        one_word = all(_number(bar.get(x)) and bar[x] == bar.get('open') for x in ('high', 'low'))
        if opening < .03 and not one_word:
            continue
        others = [r for s, r in eligible.items() if s != leader]
        unique_highest = all(r['streak'] < k for r in others)
        weak = any(r['streak'] == k and r['theme'] and r['theme'] != theme and
                   (_limit_up(bars[t].get(r['symbol'], {})) is False or
                    (_open(bars[t].get(r['symbol'], {})) is not None and _open(bars[t][r['symbol']]) < opening))
                   for r in others)
        if not (unique_highest or weak):
            continue
        birth = _rows(records.get(dates[-1-k]))
        birth_theme = birth.get(leader, {}).get('theme') if birth else None
        if not birth_theme:
            continue
        for symbol, follower in today.items():
            if symbol == leader or follower['streak'] != 1 or not _auction_universe(follower, ('00', '60')):
                continue
            if birth.get(symbol, {}).get('streak') != 1 or birth.get(symbol, {}).get('theme') != birth_theme or _limit_up(bars[t].get(symbol, {})) is not True or _limit_up(bars[prior].get(symbol, {})) is not False:
                continue
            volumes = [bars[d].get(symbol, {}).get('volume_shares') for d in dates[-6:-1]]
            vol = bars[t].get(symbol, {}).get('volume_shares')
            ratio = vol / (sum(volumes) / 5) if _number(vol) and vol >= 0 and all(_number(v) and v > 0 for v in volumes) else None
            candidate = {**follower, **auction.get(symbol, {}), 'leader': leader, 'leader_streak': k + 1,
                         'theme': birth_theme, 'vol_ratio_5d': ratio,
                         'leader_auc_gap': auction.get(leader, {}).get('p25'), 'strict_resonance': True}
            old = associated.get(symbol)
            if old is None or (-candidate['leader_streak'], leader) < (-old['leader_streak'], old['leader']):
                associated[symbol] = candidate
    # Today's official cohorts are yesterday's ladder for the auction session.
    themes = {}
    for row in today.values():
        if row['theme'] and isinstance(row['streak'], int) and _auction_universe(row, ('00', '60')):
            themes.setdefault(row['theme'], []).append(row)
    for theme, rows in themes.items():
        ladder = sorted((r for r in rows if r['streak'] >= 2), key=lambda r: (-r['streak'], r['symbol']))
        if not ladder:
            continue
        lead = ladder[0]
        second = next((r for r in ladder[1:] if r['streak'] < lead['streak']), None)
        leader = lead['symbol']
        second_symbol = second['symbol'] if second else None
        gap = auction.get(leader, {}).get('p25')
        second_gap = auction.get(second_symbol, {}).get('p25')
        succession = (_number(second_gap) and second_gap >= 3.0 and
                      (gap is None or (_number(gap) and -9.0 < gap <= 0 and second_gap > gap)))
        for follower in rows:
            symbol = follower['symbol']
            if follower['streak'] != 1 or symbol == leader:
                continue
            existing = associated.get(symbol)
            if existing is None and not include_theme_followers:
                continue
            if existing is not None and existing['leader'] != leader:
                continue
            volumes = [bars[d].get(symbol, {}).get('volume_shares') for d in dates[-6:-1]]
            vol = bars[t].get(symbol, {}).get('volume_shares')
            ratio = vol / (sum(volumes) / 5) if _number(vol) and vol >= 0 and all(_number(v) and v > 0 for v in volumes) else None
            candidate = existing or {**follower, **auction.get(symbol, {}), 'leader': leader,
                                     'leader_streak': lead['streak'], 'vol_ratio_5d': ratio,
                                     'strict_resonance': False}
            candidate.update(leader_auc_gap=gap, second_leader=second_symbol, second_auc_gap=second_gap,
                             active_leader=second_symbol if succession else leader,
                             is_succession=bool(succession), theme_follower=True)
            associated[symbol] = candidate
    for candidate in associated.values():
        for key in ('prev_upper_shadow', 'platform_high', 'is_breakout', 'prev_amt_yuan'):
            candidate.setdefault(key, None)
        candidate.setdefault('second_leader', None)
        candidate.setdefault('second_auc_gap', None)
        candidate.setdefault('active_leader', candidate['leader'])
        candidate.setdefault('is_succession', False)
        candidate.setdefault('theme_follower', False)
    return list(associated.values())


class SoloUpperShadowBreakoutSelector:
    def __init__(self, top_k=2):
        self.top_k = top_k

    def select(self, snapshot):
        pool = [c for c in snapshot.resonance_candidates
                if _auction_universe(c, ('00', '60')) and c.get('in_key_monitoring') is not True
                and _number(c.get('prev_amt_yuan')) and c['prev_amt_yuan'] >= 1.5e8
                and c.get('is_breakout') is True
                and _number(c.get('prev_upper_shadow')) and c['prev_upper_shadow'] >= .035
                and _number(c.get('p25')) and 2.5 <= c['p25'] <= 8.5
                and _number(c.get('amt25_yuan')) and c['amt25_yuan'] > 0
                and (c.get('leader_auc_gap') is None or
                     (_number(c.get('leader_auc_gap')) and c['leader_auc_gap'] > -9))]
        pool.sort(key=lambda c: (-c['p25'], c['symbol']))
        picks = tuple((c['symbol'], c['p25'], c.get('price25'), '竞价') for c in pool[:self.top_k])
        return SelectionResult((), picks, {'selected': len(picks)}, (), ())


class SymbioticResonanceSelector:
    def __init__(self, three_board=False):
        self.three_board = three_board

    def select(self, snapshot):
        pool = [c for c in snapshot.resonance_candidates if c.get('strict_resonance', True) and c.get('in_key_monitoring') is not True
                and _number(c.get('ask1_3005')) and c['ask1_3005'] > 0
                and _number(c.get('av1_3005')) and c['av1_3005'] > 0
                and _number(c.get('leader_auc_gap')) and c['leader_auc_gap'] > 0
                and (c.get('leader_streak') == 3 if self.three_board else
                     _number(c.get('vol_ratio_5d')) and c['vol_ratio_5d'] <= 1.0)]
        pool.sort(key=lambda c: (c['vol_ratio_5d'] if _number(c.get('vol_ratio_5d')) else float('inf'), c['symbol']))
        return _auction_result(pool, lambda c: c.get('vol_ratio_5d'), 'ask1_3005', 3)


class ThemeSuccessionResonanceSelector:
    def __init__(self, top_k=3):
        self.top_k = top_k

    def select(self, snapshot):
        def strength(c):
            return c.get('second_auc_gap') if c.get('is_succession') else c.get('leader_auc_gap')
        pool = [c for c in snapshot.resonance_candidates if c.get('theme_follower')
                and c.get('in_key_monitoring') is not True
                and (c.get('leader_auc_gap') is None or
                     (_number(c.get('leader_auc_gap')) and c['leader_auc_gap'] > -9))
                and _number(strength(c)) and strength(c) > 0
                and _number(c.get('p25')) and c['p25'] > 0
                and _number(c.get('amt25_yuan')) and _number(c.get('prev_amt25_yuan'))
                and c['prev_amt25_yuan'] > 0 and c['amt25_yuan'] > c['prev_amt25_yuan']
                and _number(c.get('ask1_3005')) and c['ask1_3005'] > 0
                and _number(c.get('av1_3005')) and c['av1_3005'] > 0]
        pool.sort(key=lambda c: (-strength(c), -c['p25'], c['symbol']))
        return _auction_result(pool, strength, 'ask1_3005', self.top_k)
