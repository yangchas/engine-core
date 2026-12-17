"""Regime classifiers, independent of selection and execution."""
from dataclasses import dataclass
from math import isfinite
from engine_core.sentiment_review.factors.sentiment_score import compute_sentiment_temperature
from .contracts import RegimeDecision


@dataclass(frozen=True)
class WeatherSoloRegime:
    gap_threshold: float = 0.60
    temp_threshold: float = 45.0
    top100_floor: float = -1.0
    window: int = 60
    min_periods: int = 11

    def detect(self, snapshot, history=()):
        prior = [{**r, 'time': r.get('time', '09:45')} for r in history if r.get('trade_date', '') < snapshot.trade_date and r.get('trade_date')]
        prior.sort(key=lambda r: r['trade_date'])
        raw = dict(snapshot.regime_raw)
        score = compute_sentiment_temperature(raw, prior, time='09:45', window=self.window, min_periods=self.min_periods)
        temp, gap, top = score['temperature'], raw.get('gap'), raw.get('top100_avg_pct')
        metrics = {'temperature': temp, 'gap': gap, 'top100_avg_pct': top, 'history_n': score['history_n']}
        if temp is None:
            return RegimeDecision('RED', 0, 0, metrics, ('WARMUP_INCOMPLETE',))
        if not all(isinstance(v, (int, float)) and isfinite(v) for v in (gap, top)):
            return RegimeDecision('RED', 0, 0, metrics, ('MISSING_REGIME_INPUT',))
        if gap < self.gap_threshold:
            return RegimeDecision('CROWDED', 0, 0, metrics, ('GAP_BELOW_THRESHOLD',))
        if temp >= self.temp_threshold and top > self.top100_floor:
            return RegimeDecision('WARM_SOLO', 1, .20, metrics, ())
        return RegimeDecision('COLD_SOLO', .50, .10, metrics, ())


@dataclass(frozen=True)
class PrevWeatherSoloRegime(WeatherSoloRegime):
    def detect(self, snapshot, history=()):
        prior = sorted((r for r in history if r.get('trade_date') and r['trade_date'] < snapshot.trade_date), key=lambda r: r['trade_date'])
        matching = [r for r in prior if r['trade_date'] == snapshot.prior_trade_date]
        if not matching:
            return RegimeDecision('RED', 0, 0, {'source_cutoff': snapshot.prior_trade_date + 'T09:45:00'}, ('MISSING_T1',))
        t1 = matching[-1]
        before = [{**r, 'time': r.get('time', '09:45')} for r in prior if r['trade_date'] < t1['trade_date']]
        score = compute_sentiment_temperature(t1, before, time='09:45', window=self.window, min_periods=self.min_periods)
        temp, gap, top = score['temperature'], t1.get('gap'), t1.get('top100_avg_pct')
        metrics = {'temperature': temp, 'gap': gap, 'top100_avg_pct': top, 'history_n': score['history_n'], 'source_cutoff': t1['trade_date'] + 'T09:45:00'}
        if temp is None:
            return RegimeDecision('RED', 0, 0, metrics, ('WARMUP_INCOMPLETE',))
        if not all(isinstance(v, (int, float)) and isfinite(v) for v in (gap, top)):
            return RegimeDecision('RED', 0, 0, metrics, ('MISSING_REGIME_INPUT',))
        if gap < self.gap_threshold:
            return RegimeDecision('CROWDED', 0, 0, metrics, ('GAP_BELOW_THRESHOLD',))
        label = 'WARM_SOLO' if temp >= self.temp_threshold and top > self.top100_floor else 'COLD_SOLO'
        return RegimeDecision(label, 1, .35, metrics, ())


@dataclass(frozen=True)
class Pos20Regime:
    threshold: float = 30.0

    def detect(self, snapshot, history=()):
        value = snapshot.regime_raw.get('pos20_med')
        if not isinstance(value, (int, float)) or not isfinite(value):
            return RegimeDecision('COLD', 0, 0, {'pos20_med': None}, ('MISSING_POS20',))
        warm = value >= self.threshold
        return RegimeDecision('WARM' if warm else 'COLD', 1 if warm else 0, .20 if warm else 0, {'pos20_med': value}, ())


def compute_macro_b1_series(bars_by_date):
    """Compute the equal-weight index and hysteresis using only dated bars."""
    from collections import defaultdict, deque
    from decimal import Decimal, ROUND_HALF_UP
    from statistics import median
    closes = defaultdict(lambda: deque(maxlen=20))
    ranges = defaultdict(lambda: deque(maxlen=20))
    components_history = deque(maxlen=60)
    indices = deque(maxlen=20)
    index, state, initialized = 1.0, 'BEAR', False
    result = []
    for day in sorted(bars_by_date):
        returns, above, positions = [], [], []
        lu = broken = floor = up = count = 0
        for symbol, bar in bars_by_date[day].items():
            if not str(symbol).startswith(('00', '60', '300', '301')):
                continue
            close = bar.get('close')
            if not isinstance(close, (int, float)) or not isfinite(close) or close <= 0:
                continue
            prior = bar.get('pre_close')
            high, low = bar.get('high'), bar.get('low')
            valid = lambda x: isinstance(x, (int, float)) and isfinite(x) and x > 0
            ranges[symbol].append((high if valid(high) else None, low if valid(low) else None))
            if valid(prior):
                count += 1
                band = Decimal('0.20') if str(symbol).startswith(('300', '301')) else Decimal('0.10')
                pre = Decimal(str(prior))
                upper = float((pre * (1 + band)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP))
                lower = float((pre * (1 - band)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP))
                lu += close >= upper - .015
                broken += valid(high) and high >= upper - .015 and close < upper - .015
                floor += close <= lower + .015
                up += close > prior
                window = ranges[symbol]
                if len(window) == 20 and all(h is not None and l is not None for h, l in window):
                    hi, lo = max(h for h, _ in window), min(l for _, l in window)
                    if hi > lo:
                        positions.append(100 * (close - lo) / (hi - lo))
            if not isinstance(prior, (int, float)) or not isfinite(prior) or prior <= 0:
                prior = closes[symbol][-1] if closes[symbol] else None
            if isinstance(prior, (int, float)) and isfinite(prior) and prior > 0:
                returns.append(close / prior - 1)
            closes[symbol].append(close)
            if len(closes[symbol]) == 20:
                above.append(close > sum(closes[symbol]) / 20)
        if not returns:
            continue
        ret = sum(returns) / len(returns)
        index *= 1 + ret
        indices.append(index)
        ma = sum(indices) / 20 if len(indices) == 20 else None
        pct = 100 * sum(above) / len(above) if above else None
        components = (lu if count else None, broken if count else None, floor if count else None,
                      100 * up / count if count else None, median(positions) if positions else None, pct)
        ranks = []
        for i, value in enumerate(components):
            past = [row[i] for row in components_history if row[i] is not None]
            if value is None or len(past) < 20:
                ranks.append(None)
                continue
            rank = 100 * (sum(x < value for x in past) + .5 * sum(x == value for x in past)) / len(past)
            ranks.append(100 - rank if i in (1, 2) else rank)
        eod_temp = sum(ranks) / 6 if all(x is not None for x in ranks) else None
        components_history.append(components)
        if ma is not None:
            if not initialized:
                state, initialized = ('BULL' if index > ma else 'BEAR'), True
            elif pct is not None:
                if state == 'BEAR' and index > ma and pct >= 55:
                    state = 'BULL'
                elif state == 'BULL' and index < ma and pct <= 45:
                    state = 'BEAR'
        result.append({'trade_date': day, 'mkt_ew_ret': ret, 'mkt_ew_idx': index,
                       'mkt_ma20': ma, 'above_ma20_pct': pct, 'n_stocks': len(returns), 'macro_state': state,
                       'eod_temp': eod_temp})
    return result


@dataclass(frozen=True)
class MacroB1Regime:
    allow_bear_green: bool = False
    bear_green_exposure: float = .30
    allow_bear_ice: bool = False
    bear_ice_temp_max: float = 25.0
    bear_ice_exposure: float = 1.0

    def detect(self, snapshot, history=()):
        raw = snapshot.regime_raw
        prior = sorted((dict(r, time=r.get('time', '09:45')) for r in history
                        if r.get('trade_date') and r['trade_date'] < snapshot.trade_date), key=lambda r: r['trade_date'])
        score = compute_sentiment_temperature(raw, prior, time='09:45', window=60, min_periods=11)
        temp, top, down = score['temperature'], raw.get('top100_avg_pct'), raw.get('live_limit_down')
        metrics = {'temperature': temp, 'top100_avg_pct': top, 'live_limit_down': down,
                   'macro_state': raw.get('macro_state'), 'history_n': score['history_n']}
        valid = lambda x: isinstance(x, (int, float)) and isfinite(x)
        if raw.get('macro_state') == 'BULL':
            if (valid(top) and top <= -1.5) or (valid(down) and down >= 25) or (valid(temp) and temp < 30):
                return RegimeDecision('BULL_EMERGENCY_EXIT', 0, 0, metrics, ('EMERGENCY_BRAKE',))
            return RegimeDecision('BULL', 1, .20, metrics, ())
        if raw.get('macro_state') == 'BEAR':
            ice = raw.get('prev_eod_temp')
            if self.allow_bear_ice:
                metrics['prev_eod_temp'] = ice
            if self.allow_bear_ice and valid(ice) and ice <= self.bear_ice_temp_max:
                return RegimeDecision('BEAR_ICE', self.bear_ice_exposure, .20, metrics, ())
            if self.allow_bear_green and valid(temp) and 45 <= temp < 60 and valid(top) and top > -1:
                return RegimeDecision('BEAR_GREEN', self.bear_green_exposure, self.bear_green_exposure / 5, metrics, ())
            return RegimeDecision('BEAR_CASH', 0, 0, metrics, ('MACRO_BEAR',))
        return RegimeDecision('BEAR_CASH', 0, 0, metrics, ('MISSING_MACRO_STATE',))


@dataclass(frozen=True)
class AlwaysOnBaselineRegime:
    def detect(self, snapshot, history=()):
        return RegimeDecision('BASELINE_ON', 1, .20, {}, ())


@dataclass(frozen=True)
class BearIceRegime:
    temp_max: float = 25.0
    target_exposure: float = .50
    max_single_weight: float = .10

    def detect(self, snapshot, history=()):
        temp = snapshot.regime_raw.get('prev_eod_temp')
        metrics = {'prev_eod_temp': temp}
        if isinstance(temp, (int, float)) and isfinite(temp) and temp <= self.temp_max:
            return RegimeDecision('BEAR_ICE', self.target_exposure, self.max_single_weight, metrics, ())
        return RegimeDecision('BEAR_CASH', 0, 0, metrics, ('ICE_NOT_OBSERVED',))


@dataclass(frozen=True)
class AuctionAlwaysOnRegime:
    target_exposure: float = 1.0
    max_single_weight: float = .50

    def detect(self, snapshot, history=()):
        return RegimeDecision('AUCTION_ON', self.target_exposure, self.max_single_weight, {}, ())


def evaluate_tld_trauma_state(events, trade_date, *, killer_pct=-5.0, hero_pct=5.0, include_trade_date=False):
    state, last_trigger = 'ON', None
    for event in sorted(events, key=lambda e: (e['exit_date'], e['entry_date'])):
        if event['exit_date'] > trade_date or (event['exit_date'] == trade_date and not include_trade_date):
            break
        if event['day_ret_pct'] <= killer_pct:
            state, last_trigger = 'OFF', event
        elif event['day_ret_pct'] >= hero_pct:
            state, last_trigger = 'ON', event
    return state, last_trigger


@dataclass(frozen=True)
class LklSpaceDragonRegime:
    target_exposure: float = 1.0
    max_single_weight: float = 1.0

    def detect(self, snapshot, history=()):
        bucket = (snapshot.lkl_meta or {}).get('height_vs_brk4_bucket')
        active = bucket in ('EQUAL_PREV', 'ABOVE_PREV', 'NO_PRIOR')
        sentiment = (snapshot.lkl_meta or {}).get('retail_sentiment')
        factor = {'EUPHORIA_BRAKE': .35, 'NORMAL': .65, 'DESPAIR_BOOST': 1.0}.get(sentiment, 1.0)
        return RegimeDecision('LKL_A_ON' if active else 'LKL_A_OFF',
                              self.target_exposure * factor if active else 0.0,
                              self.max_single_weight * factor if active else 0.0,
                              {'height_vs_brk4_bucket': bucket, 'retail_sentiment': sentiment,
                               'retail_sentiment_factor': factor}, ())


@dataclass(frozen=True)
class LklFirstBreakRegime:
    target_exposure: float = 1.0
    max_single_weight: float = 1.0
    max_mine_ge80: int = 2

    def detect(self, snapshot, history=()):
        count = (snapshot.lkl_meta or {}).get('mkt_ge80_10d_cnt_t1')
        active = isinstance(count, int) and not isinstance(count, bool) and 0 <= count <= self.max_mine_ge80
        sentiment = (snapshot.lkl_meta or {}).get('retail_sentiment')
        factor = .5 if sentiment == 'EUPHORIA_BRAKE' else 1.0
        return RegimeDecision('LKL_B_ON' if active else 'LKL_B_OFF',
                              self.target_exposure * factor if active else 0.0,
                              self.max_single_weight * factor if active else 0.0,
                              {'mkt_ge80_10d_cnt_t1': count, 'retail_sentiment': sentiment,
                               'retail_sentiment_factor': factor}, ())


@dataclass(frozen=True)
class TldPoolTraumaRegime:
    target_exposure: float = 1.0
    max_single_weight: float = 1.0
    max_pool_count: int = 30

    def detect(self, snapshot, history=()):
        meta = snapshot.tld_meta or {}
        pool_count = meta.get('pool_count', len(snapshot.tld_auction_candidates))
        trauma_state = meta.get('trauma_state', 'ON')
        metrics = {'pool_count': pool_count, 'max_pool_count': self.max_pool_count, 'trauma_state': trauma_state}
        if pool_count > self.max_pool_count:
            return RegimeDecision('TLD_OFF', 0.0, 0.0, metrics, (f'POOL_OVERFLOW:{pool_count}>{self.max_pool_count}',))
        if trauma_state != 'ON':
            return RegimeDecision('TLD_OFF', 0.0, 0.0, metrics, ('TRAUMA_SLEEP',))
        return RegimeDecision('TLD_ON', self.target_exposure, self.max_single_weight, metrics, ('TLD_ACTIVE',))


class ExpectationGapCapacityRegime:
    def __init__(self, *, min_top5_net_yi=None, max_yhot_top3_45=None):
        self.min_top5_net_yi = min_top5_net_yi
        self.max_yhot_top3_45 = max_yhot_top3_45

    def detect(self, snapshot, history=()):
        meta = dict(snapshot.egc45_meta or {})
        status, div45 = meta.get('status'), meta.get('div45')
        candidates = tuple(snapshot.egc45_candidates or ())
        artifact = (snapshot.regime_raw or {}).get('preopen_market_history') or {}
        crowd_alert = artifact.get('high_board_crowd_alert') is True
        metrics = {'status': status or 'UNSET', 'div45': div45,
                   's1_count': int(meta.get('s1_count') or 0), 's2_count': int(meta.get('s2_count') or 0),
                   'union_count': len(candidates), 'high_board_crowd_alert': crowd_alert,
                   'hp_45_top5_net_yi': meta.get('hp_45_top5_net_yi'), 'yhot_top3_45': meta.get('yhot_top3_45')}
        if status != 'READY':
            return RegimeDecision('EGC45_OFF', 0.0, 0.0, metrics, (str(status or 'EGC45_DATA_UNAVAILABLE'),))
        if not isinstance(div45, (int, float)) or isinstance(div45, bool) or not isfinite(div45) or div45 >= 3.5:
            return RegimeDecision('EGC45_OFF', 0.0, 0.0, metrics, ('DIV45_BRAKE',))
        hp_net, yhot = meta.get('hp_45_top5_net_yi'), meta.get('yhot_top3_45')
        if self.min_top5_net_yi is not None and (not isinstance(hp_net, (int, float)) or isinstance(hp_net, bool) or not isfinite(hp_net) or hp_net < self.min_top5_net_yi):
            return RegimeDecision('EGC45_OFF', 0.0, 0.0, metrics, ('EVO_WEAK_FLOW_BRAKE',))
        if self.max_yhot_top3_45 is not None and isinstance(yhot, (int, float)) and not isinstance(yhot, bool) and isfinite(yhot) and yhot > self.max_yhot_top3_45:
            return RegimeDecision('EGC45_OFF', 0.0, 0.0, metrics, ('EVO_OLD_HOT_CLIMAX_BRAKE',))
        if not candidates:
            return RegimeDecision('EGC45_OFF', 0.0, 0.0, metrics, ('NO_EGC45_SIGNAL',))
        if crowd_alert:
            return RegimeDecision('EGC45_ON', 0.5, 1.0 / 6.0, metrics, ('CROWD_ALERT_HALF',))
        return RegimeDecision('EGC45_ON', 1.0, 1.0 / 3.0, metrics, ('EGC45_DUAL_READY',))


class Tfd45Regime:
    def __init__(self, min_top5_net_yi=25.0, max_yhot_top3_45=5.0):
        self.min_top5_net_yi, self.max_yhot_top3_45 = min_top5_net_yi, max_yhot_top3_45

    def detect(self, snapshot, history=()):
        meta = dict(snapshot.egc45_meta or {})
        div, flow, hot = (meta.get(k) for k in ('div45', 'hp_45_top5_net_yi', 'yhot_top3_45'))
        valid = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and isfinite(x)
        on = (meta.get('status') == 'READY' and valid(div) and div < 3.5
              and valid(flow) and flow >= self.min_top5_net_yi and valid(hot)
              and hot <= self.max_yhot_top3_45 and bool(snapshot.tfd45_candidates))
        return RegimeDecision('TFD45_ON' if on else 'TFD45_OFF', 1.0 if on else 0.0,
                              .5 if on else 0.0, meta, ('TFD45_READY' if on else 'TFD45_GATE',))


@dataclass(frozen=True)
class CybSpace1bRegime:
    target_exposure: float = 1.0
    max_single_weight: float = 0.5

    def detect(self, snapshot, history=()):
        bucket = (snapshot.lkl_meta or {}).get('height_vs_brk4_bucket')
        active = bucket == 'ABOVE_PREV'
        return RegimeDecision('CYB_1B_ON' if active else 'CYB_1B_OFF',
                              self.target_exposure if active else 0.0,
                              self.max_single_weight if active else 0.0,
                              {'height_vs_brk4_bucket': bucket}, ())
