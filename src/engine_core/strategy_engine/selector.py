"""Theme and candidate selection."""
from dataclasses import dataclass
from math import isfinite
from .contracts import SelectionResult


def _get(row, key, default=None):
    return row.get(key, default) if isinstance(row, dict) else getattr(row, key, default)


def _number(value):
    return isinstance(value, (float, int)) and isfinite(value)


def _theme_pool(snapshot):
    return [c for c in snapshot.auction_candidates
            if _get(c, 'in_top10_theme') is True
            and _get(c, 'streak') in (1, 2)
            and (symbol := _get(c, 'symbol')) and not symbol.startswith(('4', '8', '92'))
            and (name := _get(c, 'name')) and 'ST' not in name.upper() and '退' not in name]


def _theme_result(snapshot, scored):
    history = snapshot.regime_raw.get('preopen_market_history') or {}
    limit = 1 if history.get('high_board_crowd_alert') is True else 3
    chosen = scored[:limit]
    picks = tuple((_get(c, 'symbol'), score, _get(c, 'price25'), _get(c, 'theme_label'))
                  for c, score in chosen)
    return SelectionResult(tuple(dict.fromkeys(p[3] for p in picks)), picks, {'selected': len(picks)})


@dataclass(frozen=True)
class ThemePeerRelay0925Selector:
    def select(self, snapshot):
        pool = [c for c in _theme_pool(snapshot)
                if all(_number(_get(c, k)) for k in ('theme_loo_up_ratio', 'pos20', 'open_gap', 'theme_rank'))
                and _get(c, 'theme_loo_up_ratio') >= .5 and _get(c, 'pos20') <= .67
                and 0 <= _get(c, 'open_gap') <= .06]
        pool.sort(key=lambda c: (-_get(c, 'theme_loo_up_ratio'), _get(c, 'pos20'),
                                 _get(c, 'theme_rank'), _get(c, 'symbol')))
        return _theme_result(snapshot, [(c, _get(c, 'theme_loo_up_ratio')) for c in pool])


@dataclass(frozen=True)
class ThemeFunnel1B2B0925Selector:
    def select(self, snapshot):
        keys = ('pos20', 'late_auc_lift', 'theme_loo_up_ratio', 'theme_crowding_multiple', 'theme_t1_1b_cnt', 'theme_rank')
        pool = [c for c in _theme_pool(snapshot) if all(_number(_get(c, k)) for k in keys)
                and _get(c, 'theme_crowding_multiple') <= 2 and _get(c, 'theme_t1_1b_cnt') >= 1]
        def values(c):
            return (-_get(c, 'pos20'), _get(c, 'late_auc_lift'), _get(c, 'theme_loo_up_ratio'))
        vectors = [values(c) for c in pool]
        def percentile(value, column):
            return (sum(x < value for x in column) + (sum(x == value for x in column) - 1) / 2) / (len(column) - 1) if len(column) > 1 else .5
        scored = [(c, sum(percentile(v, [row[i] for row in vectors]) for i, v in enumerate(values(c)))) for c in pool]
        scored.sort(key=lambda item: (-item[1], _get(item[0], 'theme_rank'), _get(item[0], 'symbol')))
        return _theme_result(snapshot, scored)


@dataclass(frozen=True)
class SoloVol3xLift35Selector:
    top_k: int = 3

    def select(self, snapshot):
        pool = []
        for c in snapshot.solo_vol3x_candidates:
            symbol, name = _get(c, 'symbol'), _get(c, 'name')
            q = (snapshot.quotes_093505 or {}).get(symbol, {})
            ask = q.get('ap1_milli') / 1000 if _number(q.get('ap1_milli')) else _get(c, 'ask1_35')
            av = q.get('av1', _get(c, 'av1_35'))
            lift = _get(c, 'lift_35')
            if (not symbol or not name or 'ST' in name.upper() or '退' in name or
                    _get(c, 'in_key_monitoring') is True or not _number(lift) or lift <= 0 or
                    not _number(ask) or ask <= 0 or not _number(av) or av <= 0):
                continue
            pool.append((c, ask))
        pool.sort(key=lambda item: (-_get(item[0], 'lift_35'), _get(item[0], 'symbol')))
        history = snapshot.regime_raw.get('preopen_market_history') or {}
        alert = history.get('high_board_crowd_alert') is True or any(_get(c, 'high_board_crowd_alert') is True for c, _ in pool)
        selected, seen = [], set()
        for c, ask in pool:
            if _get(c, 'symbol') not in seen and len(selected) < (1 if alert else self.top_k):
                selected.append((c, ask)); seen.add(_get(c, 'symbol'))
        evidence = tuple({'symbol': _get(c, 'symbol'), 'rank': i, 'reason': f"板块{_get(c, 'theme')}，放量{_get(c, 'crowding_multiple'):.2f}倍，拉升{_get(c, 'lift_35'):.2f}%"} for i, (c, _) in enumerate(selected, 1))
        picks = tuple((_get(c, 'symbol'), _get(c, 'lift_35'), ask, _get(c, 'theme')) for c, ask in selected)
        return SelectionResult(tuple(dict.fromkeys(_get(c, 'theme') for c, _ in selected)), picks, {'selected': len(picks)}, (), evidence)


@dataclass(frozen=True)
class MainThemeNormalizedAccelSelector:
    top_themes: int = 3
    top_k: int = 5
    max_gem: int = 2
    min_ipos: float = .70
    min_amt_yuan: float = 3e7
    max_ret_limit_ratio: float = .80

    def select(self, snapshot):
        themes = snapshot.themes
        if isinstance(themes, dict):
            themes = [dict(v, theme=k) if isinstance(v, dict) else {'theme': k, 'p45': v} for k, v in themes.items()]
        ranked = sorted((t for t in themes if _number(_get(t, 'p45'))), key=lambda t: (-_get(t, 'p45'), str(_get(t, 'theme', _get(t, 'name', '')))))
        names = tuple(_get(t, 'theme', _get(t, 'name')) for t in ranked[:self.top_themes])
        pool = [c for c in snapshot.candidates if _get(c, 'theme') in names]
        counts = {'theme_pool': len(pool)}
        pool = [c for c in pool if str(_get(c, 'symbol', '')).startswith(('00', '60', '300', '301')) and _get(c, 'name') and 'ST' not in _get(c, 'name').upper() and '退' not in _get(c, 'name')]
        counts['after_universe'] = len(pool)
        pool = [c for c in pool if _number(_get(c, 'prev_streak')) and _get(c, 'prev_streak') < 2 and _get(c, 'prev_broken') == 0]
        counts['after_landmine'] = len(pool)
        pool = [c for c in pool if _number(_get(c, 'ask1')) and _get(c, 'ask1') > 0 and _number(_get(c, 'av1')) and _get(c, 'av1') > 0]
        counts['after_buyable'] = len(pool)
        def limit(c):
            return 20.0 if _get(c, 'symbol').startswith(('300', '301')) else 10.0
        pool = [c for c in pool if all(_number(_get(c, k)) for k in ('intraday_pos_45', 'amt_45_yuan', 'ret_45', 'ret_25')) and _get(c, 'intraday_pos_45') >= self.min_ipos and _get(c, 'amt_45_yuan') >= self.min_amt_yuan and _get(c, 'ret_45') <= self.max_ret_limit_ratio * limit(c)]
        counts['after_guardrails'] = len(pool)
        pool.sort(key=lambda c: (-(_get(c, 'ret_45') - _get(c, 'ret_25')) / limit(c), _get(c, 'symbol')))
        picks, evidence, seen, gems = [], [], set(), 0
        for c in pool:
            symbol = _get(c, 'symbol')
            gem = symbol.startswith(('300', '301'))
            if symbol in seen or (gem and gems >= self.max_gem):
                continue
            if len(picks) >= self.top_k:
                break
            picks.append((symbol, (_get(c, 'ret_45') - _get(c, 'ret_25')) / limit(c), _get(c, 'ask1'), _get(c, 'theme')))
            path = _get(c, 'ret_45') - _get(c, 'ret_25')
            evidence.append({**{k: _get(c, k) for k in ('symbol', 'name', 'theme', 'ret_25', 'ret_45', 'intraday_pos_45', 'ask1', 'av1', 'prev_streak', 'prev_broken')},
                             'rank': len(picks), 'board': '创业板' if gem else '主板', 'limit_pct': limit(c),
                             'path_25_45': path, 'norm_accel': path / limit(c), 'amt_45_yi': _get(c, 'amt_45_yuan') / 1e8})
            seen.add(symbol)
            gems += int(gem)
        counts.update(selected=len(picks), gem_count=gems)
        details = tuple({'theme': _get(t, 'theme', _get(t, 'name')), 'p45': _get(t, 'p45')} for t in ranked[:self.top_themes])
        return SelectionResult(names, tuple(picks), counts, details, tuple(evidence))


@dataclass(frozen=True)
class LowPos20SectorSelector:
    top_themes: int = 3
    top_k: int = 5
    max_gem: int = 2
    min_theme_members: int = 5
    prefer_up45_in_bear: bool = False

    def select(self, snapshot):
        themes = snapshot.themes
        if isinstance(themes, dict):
            themes = [dict(v, theme=k) for k, v in themes.items()]
        themes = [t for t in themes if _number(_get(t, 'pos20_prev')) and
                  (_get(t, 'members', _get(t, 'n')) is None or
                   (isinstance(_get(t, 'members', _get(t, 'n')), (int, float)) and _get(t, 'members', _get(t, 'n')) >= self.min_theme_members))]
        def percentile(value, values):
            return (sum(x < value for x in values) + .5 * sum(x == value for x in values)) / len(values)
        if self.prefer_up45_in_bear and snapshot.regime_raw.get('macro_state') == 'BEAR':
            # Missing breadth is ranked below every observed breadth.
            pos = [-_get(t, 'pos20_prev') for t in themes]
            breadth = [_get(t, 'up45') if _number(_get(t, 'up45')) else -1 for t in themes]
            themes = sorted(themes, key=lambda t: (-(percentile(-_get(t, 'pos20_prev'), pos) + percentile(_get(t, 'up45') if _number(_get(t, 'up45')) else -1, breadth)), str(_get(t, 'theme', _get(t, 'name', '')))))
        else:
            themes = sorted(themes, key=lambda t: (_get(t, 'pos20_prev'), str(_get(t, 'theme', _get(t, 'name', '')))))
        themes = themes[:self.top_themes]
        names = tuple(_get(t, 'theme', _get(t, 'name')) for t in themes)
        pool = [c for c in snapshot.candidates if _get(c, 'theme') in names]
        counts = {'theme_pool': len(pool)}
        pool = [c for c in pool if str(_get(c, 'symbol', '')).startswith(('00', '60', '300', '301')) and _get(c, 'name') and 'ST' not in _get(c, 'name').upper() and '退' not in _get(c, 'name') and _number(_get(c, 'pos20_prev'))]
        counts['after_universe'] = len(pool)
        pool = [c for c in pool if _number(_get(c, 'ask1')) and _get(c, 'ask1') > 0 and _number(_get(c, 'av1')) and _get(c, 'av1') > 0]
        counts['after_buyable'] = len(pool)
        def accel(c):
            value = _get(c, 'norm_accel')
            if _number(value): return value
            a, b = _get(c, 'ret_45'), _get(c, 'ret_25')
            return (a-b)/(20 if _get(c, 'symbol').startswith(('300', '301')) else 10) if _number(a) and _number(b) else None
        pool.sort(key=lambda c: (_get(c, 'pos20_prev'), -(accel(c) if accel(c) is not None else float('-inf')), _get(c, 'symbol')))
        picks, evidence, seen, gems = [], [], set(), 0
        for c in pool:
            symbol = _get(c, 'symbol'); gem = symbol.startswith(('300', '301'))
            if symbol in seen or (gem and gems >= self.max_gem): continue
            if len(picks) >= self.top_k: break
            a, b, amount = _get(c, 'ret_45'), _get(c, 'ret_25'), _get(c, 'amt_45_yuan')
            score = accel(c)
            picks.append((symbol, score, _get(c, 'ask1'), _get(c, 'theme')))
            evidence.append({**{k: _get(c, k) for k in ('symbol', 'name', 'theme', 'ret_25', 'ret_45', 'intraday_pos_45', 'ask1', 'av1', 'prev_streak', 'prev_broken', 'pos20_prev')},
                             'rank': len(picks), 'board': '创业板' if gem else '主板', 'limit_pct': 20 if gem else 10,
                             'path_25_45': a-b if _number(a) and _number(b) else None, 'norm_accel': score,
                             'amt_45_yi': amount / 1e8 if _number(amount) else None})
            seen.add(symbol); gems += int(gem)
        counts.update(selected=len(picks), gem_count=gems)
        return SelectionResult(names, tuple(picks), counts, tuple(dict(t) for t in themes), tuple(evidence))


def _auction_universe(c, prefixes):
    symbol, name = str(_get(c, 'symbol', '')), _get(c, 'name')
    return symbol.startswith(prefixes) and bool(name) and 'ST' not in name.upper() and '退' not in name


def _auction_result(pool, score, price, top_k=None):
    if top_k is not None:
        pool = pool[:top_k]
    volume = price.replace('ask1_', 'av1_')
    picks = tuple((_get(c, 'symbol'), score(c), _get(c, price), '竞价') for c in pool
                  if _number(_get(c, price)) and _get(c, price) > 0
                  and _number(_get(c, volume)) and _get(c, volume) > 0)
    return SelectionResult((), picks, {'selected': len(picks)}, (), ())


@dataclass(frozen=True)
class ChiNextIceBigDropSelector:
    top_k: int = 5
    min_amt25_yuan: float = 1e7
    max_prev_pct: float = -5.0
    max_relay_pct: float = 12.0

    def select(self, snapshot):
        pool = [c for c in snapshot.auction_candidates if _auction_universe(c, ('300', '301'))
                and _get(c, 'in_key_monitoring') is not True and _get(c, 'prev_is_lu') is False
                and all(_number(_get(c, k)) for k in ('pos20_prev', 'prev_pct_chg', 'amt25_yuan'))
                and _get(c, 'prev_pct_chg') < self.max_relay_pct and _get(c, 'prev_pct_chg') <= self.max_prev_pct
                and _get(c, 'amt25_yuan') >= self.min_amt25_yuan]
        pool.sort(key=lambda c: (_get(c, 'pos20_prev'), _get(c, 'symbol')))
        return _auction_result(pool, lambda c: _get(c, 'pos20_prev'), 'ask1_3005', self.top_k)


@dataclass(frozen=True)
class HighPosAuctionContSelector:
    min_pos20: float = 70.0
    min_amt25_yuan: float = 5e7
    min_p25: float = 3.0
    max_p25: float = 8.0
    max_prev_auc_rank: int = 300

    def select(self, snapshot):
        pool = [c for c in snapshot.auction_candidates if _auction_universe(c, ('00', '60', '300', '301'))
                and _get(c, 'in_key_monitoring') is not True
                and all(_number(_get(c, k)) for k in ('pos20_prev', 'amt25_yuan', 'p25', 'p32', 'prev_auc_rank'))
                and _get(c, 'pos20_prev') > self.min_pos20 and _get(c, 'amt25_yuan') >= self.min_amt25_yuan
                and self.min_p25 <= _get(c, 'p25') <= self.max_p25 and _get(c, 'p32') >= _get(c, 'p25')
                and _get(c, 'prev_auc_rank') <= self.max_prev_auc_rank]
        pool.sort(key=lambda c: (-_get(c, 'amt25_yuan'), _get(c, 'symbol')))
        history = snapshot.regime_raw.get('preopen_market_history')
        top_k = 1 if isinstance(history, dict) and history.get('high_board_crowd_alert') is True else None
        return _auction_result(pool, lambda c: _get(c, 'amt25_yuan'), 'ask1_3205', top_k)


@dataclass(frozen=True)
class DragonTigerSeatSelector:
    def select(self, snapshot):
        pool = [c for c in snapshot.auction_candidates
                if _auction_universe(c, ('00', '60', '300', '301'))
                and _get(c, 'prev_is_lu') is False and _get(c, 'in_key_monitoring') is False
                and _get(c, 'has_premium_buy') is True and _get(c, 'has_toxic_buy') is False
                and _get(c, 'has_lhasa_buy') is False
                and all(_number(_get(c, k)) for k in ('amt25_yuan', 'p25', 'dt_net_buy_ratio'))
                and _get(c, 'amt25_yuan') >= 10_000_000 and -5 <= _get(c, 'p25') <= 8]
        pool.sort(key=lambda c: (-_get(c, 'dt_net_buy_ratio'), _get(c, 'symbol')))
        return _auction_result(pool, lambda c: _get(c, 'dt_net_buy_ratio'), 'ask1_3005', 3)


@dataclass(frozen=True)
class ExtremeIceLowVol45Selector:
    top_k: int = 3

    def select(self, snapshot):
        pool = []
        for c in snapshot.candidates:
            symbol, name = str(_get(c, 'symbol', '')), _get(c, 'name')
            if not _auction_universe(c, ('00', '60', '300', '301')) or name.upper().startswith(('N', 'C')) or _get(c, 'in_key_monitoring') is True:
                continue
            pos, vr, amount, r25 = (_get(c, k) for k in ('pos20_prev', 'vol_ratio_5d', 'prev_amt_yuan', 'ret_25'))
            r45 = _get(c, 'ice_ret_45', _get(c, 'ret_45'))
            ask = _get(c, 'ice_ask1', _get(c, 'ask1'))
            av = _get(c, 'ice_av1', _get(c, 'av1'))
            if (all(_number(x) for x in (pos, vr, amount, r25, r45, ask, av)) and
                    pos <= 30 and vr <= 1 and amount >= 5e7 and -5 <= r25 < 0 and r45 > r25 and ask > 0 and av > 0):
                pool.append((symbol, pos, vr, r25, r45, ask))
        pool.sort(key=lambda r: (r[1], r[0]))
        selected, seen = [], set()
        for row in pool:
            if row[0] not in seen and len(selected) < self.top_k:
                selected.append(row)
                seen.add(row[0])
        picks = tuple((s, -pos, ask, '') for s, pos, vr, r25, r45, ask in selected)
        evidence = tuple({'symbol': s, 'rank': i, 'reason': f'pos20={pos:.2f}, vr5={vr:.2f}, ret25->ret45={r25:.2f}->{r45:.2f}'}
                         for i, (s, pos, vr, r25, r45, ask) in enumerate(selected, 1))
        return SelectionResult((), picks, {'selected': len(picks)}, (), evidence)


class ExpectationGapCapacitySelector:
    def select(self, snapshot):
        ordered = sorted(snapshot.egc45_candidates or (), key=lambda c: (-float(c['amt_45_wan']), str(c['symbol'])))
        chosen, seen = [], set()
        for c in ordered:
            symbol = str(c['symbol'])
            if symbol in seen:
                continue
            seen.add(symbol)
            chosen.append(c)
            if len(chosen) == 3:
                break
        themes = tuple(dict.fromkeys(str(c.get('theme') or '') for c in chosen if c.get('theme')))
        picks = tuple((str(c['symbol']), float(c['amt_45_wan']), c.get('ref_px_45'), str(c.get('theme') or '')) for c in chosen)
        counts = {'s1_selected': sum('S1' in str(c.get('mode_tag') or '') for c in chosen),
                  's2_selected': sum('S2' in str(c.get('mode_tag') or '') for c in chosen), 'selected': len(chosen)}
        details = tuple({'theme': th, 'p45': next((c.get('theme_chg_45') for c in chosen if c.get('theme') == th), None)} for th in themes)
        evidence = []
        for rank, c in enumerate(chosen, 1):
            ret25 = c.get('tick_open_ret_45') if c.get('tick_open_ret_45') is not None else c.get('ret_25')
            ret45 = c.get('ret_45')
            evidence.append({'rank': rank, 'symbol': str(c['symbol']), 'name': c.get('name') or c['symbol'],
                'theme': c.get('theme') or '预期差容量', 'board': c.get('board') or ('20cm' if str(c['symbol']).startswith(('30', '68')) else '10cm'),
                'ret_25': ret25, 'ret_45': ret45, 'path_25_45': ret45 - ret25 if ret25 is not None and ret45 is not None else None,
                'norm_accel': c.get('vwap_dev_45'), 'intraday_pos_45': c.get('intraday_pos_45'),
                'amt_45_yi': float(c['amt_45_wan']) / 1e4, 'amt25_yuan': c.get('amt25_yuan'), 'ask1': c.get('ref_px_45'),
                'prev_streak': int(c.get('prev_streak') or 0), 'prev_broken': int(c.get('prev_broken') or 0),
                **{k: c.get(k) for k in ('mode_tag', 'plate_net_45', 'profit_ratio_prev', 'pos20_prev', 'vwap_dev_45')}})
        return SelectionResult(themes, picks, counts, details, tuple(evidence))


class Tfd45Selector:
    def __init__(self, top_k=2):
        self.top_k = top_k

    def select(self, snapshot):
        from dataclasses import replace
        rows = sorted(snapshot.tfd45_candidates or (), key=lambda c: (-float(c['amt_45_wan']), str(c['symbol'])))
        unique = list({c['symbol']: c for c in reversed(rows)}.values())
        unique.sort(key=lambda c: (-float(c['amt_45_wan']), str(c['symbol'])))
        return ExpectationGapCapacitySelector().select(replace(snapshot, egc45_candidates=unique[:self.top_k]))


@dataclass(frozen=True)
class TldAuctionLiftSelector:
    min_pct_chg_t2: float = 6.5
    min_amt_t2_yi: float = 1.0
    max_pct_chg_t1: float = -5.0
    min_dde_ratio_t1: float = -10.0
    min_d_chg_20_24: float = 0.3
    min_chg_24: float = 0.0
    max_chg_24: float = 4.0
    limit_tol: float = 0.03
    max_picks: int = 1

    def select(self, snapshot):
        rows = snapshot.tld_auction_candidates
        keys = ('px_24', 'close_t1', 'limit_pct', 'pct_chg_t2', 'amt_t2_yi',
                'pct_chg_t1', 'dde_ratio_t1', 'd_chg_20_24', 'chg_24')
        pool = [c for c in rows if str(c.get('symbol') or '').startswith(('00', '60', '300', '301')) and c.get('sig24_buyable') == 1
                and all(_number(c.get(k)) for k in keys)
                and c['px_24'] > 0 and c['close_t1'] > 0 and c['limit_pct'] > 0
                and c['pct_chg_t2'] >= self.min_pct_chg_t2 and c['amt_t2_yi'] >= self.min_amt_t2_yi
                and c['pct_chg_t1'] <= self.max_pct_chg_t1 and c['dde_ratio_t1'] >= self.min_dde_ratio_t1
                and c['d_chg_20_24'] >= self.min_d_chg_20_24
                and self.min_chg_24 < c['chg_24'] <= self.max_chg_24]
        pool.sort(key=lambda c: (-c['d_chg_20_24'], c['symbol']))
        chosen = pool[:self.max_picks]
        evidence = []
        for c in chosen:
            item = {k: c.get(k) for k in ('symbol', 'name', 'pct_chg_t2', 'amt_t2_yi', 'pct_chg_t1', 'dde_ratio_t1', 'chg_20', 'chg_24', 'd_chg_20_24', 'px_24', 'close_t1', 'limit_pct')}
            amount = c.get('match_amt_24_wan')
            if not _number(amount) and _number(c.get('match_amt_24_yuan')):
                amount = c['match_amt_24_yuan'] / 10000
            if _number(amount):
                item['match_amt_24_wan'] = round(amount, 1)
            item['limit_order_px'] = round(min(c['close_t1'] * (1 + c['limit_pct'] / 100), c['px_24'] * (1 + self.limit_tol)), 4)
            evidence.append(item)
        picks = tuple((c['symbol'], c.get('name') or c['symbol'], e['limit_order_px'], float(c['d_chg_20_24'])) for c, e in zip(chosen, evidence))
        return SelectionResult((), picks, {'input': len(rows), 'eligible': len(pool), 'selected': len(picks)}, evidence=tuple(evidence))


def _lkl_pool(snapshot, rows, streak_key, maximum_key):
    from .lkl import is_lkl_permitted, limit_pct_for_symbol

    maximum = (snapshot.lkl_meta or {}).get(maximum_key)
    pool = []
    for c in rows:
        symbol = c.get('symbol')
        keys = (streak_key, 'amt_t1_yi', 'px_24', 'chg_24', 'limit_pct', 'limit_up_t')
        if (not is_lkl_permitted(symbol, c.get('name')) or c.get('in_key_monitoring') is True
                or not all(_number(c.get(k)) for k in keys) or not _number(maximum)
                or c['limit_pct'] != limit_pct_for_symbol(symbol)
                or c[streak_key] < 3 or c[streak_key] < maximum - 1
                or c.get('limit_state_24') is None or c.get('limit_state_24') == 1 or c['px_24'] <= 0 or c['limit_up_t'] <= 0
                or c['chg_24'] >= c['limit_pct'] - .3):
            continue
        pool.append(c)
    return pool


def _lkl_result(rows, pool, top_k, score_key):
    evidence = tuple({**c, 'rank': i, 'limit_order_px': round(float(c['limit_up_t']), 2)}
                     for i, c in enumerate(pool[:2], 1))
    picks = tuple((c['symbol'], c['name'], round(float(c['limit_up_t']), 2),
                   float(c[score_key])) for c in pool[:top_k])
    return SelectionResult((), picks, {'input': len(rows), 'eligible': len(pool), 'selected': len(picks)}, evidence=evidence)


@dataclass(frozen=True)
class LklSpaceDragonSelector:
    top_k: int = 1
    min_amt_yi: float = 5.0
    min_d_chg_20_24: float = -3.0

    def select(self, snapshot):
        rows = snapshot.lkl_space_candidates or ()
        pool = [c for c in _lkl_pool(snapshot, rows, 'lb_t1', 'mkt_max_lb_t1')
                if c['amt_t1_yi'] > self.min_amt_yi and _number(c.get('d_chg_20_24'))
                and c['d_chg_20_24'] >= self.min_d_chg_20_24]
        pool.sort(key=lambda c: (-int(bool(c.get('is_sole_top_t1'))), -c['lb_t1'],
                                 -c['d_chg_20_24'], -c['amt_t1_yi'], c['symbol']))
        return _lkl_result(rows, pool, self.top_k, 'd_chg_20_24')


@dataclass(frozen=True)
class LklFirstBreakSelector:
    top_k: int = 1

    def select(self, snapshot):
        rows = snapshot.lkl_break_candidates or ()
        pool = [c for c in _lkl_pool(snapshot, rows, 'lb_t2', 'mkt_max_lb_t2') if c.get('lb_t1') == 0]
        pool.sort(key=lambda c: (-c['lb_t2'], -c['amt_t1_yi'], c['symbol']))
        return _lkl_result(rows, pool, self.top_k, 'lb_t2')


@dataclass(frozen=True)
class CybSpace1bSelector:
    top_k: int = 2
    chg_lo: float = -2.0
    chg_hi: float = 8.0
    min_d_chg: float = -2.0

    def select(self, snapshot):
        from .lkl import is_cyb_permitted
        rows = snapshot.cyb_space_1b_candidates or ()
        pool = []
        for c in rows:
            if (not is_cyb_permitted(c.get('symbol'), c.get('name'))
                    or c.get('in_key_monitoring') is True or c.get('lb_t1') != 1
                    or c.get('limit_pct') != 20 or c.get('limit_state_24') in (None, 1)
                    or not all(_number(c.get(k)) for k in ('amt_t1_yi', 'px_24', 'limit_up_t', 'chg_24', 'd_chg_20_24'))
                    or min(c['amt_t1_yi'], c['px_24'], c['limit_up_t']) <= 0
                    or not self.chg_lo <= c['chg_24'] <= self.chg_hi
                    or c['d_chg_20_24'] < self.min_d_chg):
                continue
            pool.append(c)
        pool.sort(key=lambda c: (-c['amt_t1_yi'], c['symbol']))
        def limit(c):
            return min(round(c['px_24'] * 1.03, 2), round(float(c['limit_up_t']), 2))
        evidence = tuple({**c, 'rank': i, 'limit_order_px': limit(c)} for i, c in enumerate(pool[:4], 1))
        picks = tuple((c['symbol'], c['name'], limit(c), float(c['amt_t1_yi'])) for c in pool[:self.top_k])
        return SelectionResult((), picks, {'input': len(rows), 'eligible': len(pool), 'selected': len(picks)}, evidence=evidence)
