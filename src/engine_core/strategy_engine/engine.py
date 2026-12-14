"""Composition and dated rolling history."""
from dataclasses import asdict, dataclass, replace
import json
import math
from pathlib import Path
from .regime import Tfd45Regime, ExpectationGapCapacityRegime, WeatherSoloRegime, PrevWeatherSoloRegime, MacroB1Regime, AlwaysOnBaselineRegime, BearIceRegime, AuctionAlwaysOnRegime, TldPoolTraumaRegime
from .selector import Tfd45Selector, TldAuctionLiftSelector, ExpectationGapCapacitySelector, MainThemeNormalizedAccelSelector, LowPos20SectorSelector, ChiNextIceBigDropSelector, HighPosAuctionContSelector, DragonTigerSeatSelector, ExtremeIceLowVol45Selector, SoloVol3xLift35Selector, ThemePeerRelay0925Selector, ThemeFunnel1B2B0925Selector
from .portfolio import SyncSwitchPortfolioPolicy, EodLuHoldPortfolioPolicy
from .regime import LklSpaceDragonRegime, LklFirstBreakRegime, CybSpace1bRegime
from .selector import LklSpaceDragonSelector, LklFirstBreakSelector, CybSpace1bSelector
from .resonance import SymbioticResonanceSelector, ThemeSuccessionResonanceSelector, SoloUpperShadowBreakoutSelector


class RegimeHistoryStore:
    def __init__(self, path):
        self.path = Path(path)

    def before(self, current_date):
        if not self.path.exists():
            return []
        records = {}
        with self.path.open(encoding='utf-8') as stream:
            for line in stream:
                if line.strip():
                    item = json.loads(line)
                    if item['trade_date'] < current_date:
                        records[item['trade_date']] = item
        return [records[d] for d in sorted(records)]

    def append(self, record, overwrite=False):
        date = record['trade_date']
        if self.path.exists():
            lines = self.path.read_text(encoding='utf-8').splitlines()
            for idx, line in enumerate(lines):
                if line.strip():
                    previous = json.loads(line)
                    if previous['trade_date'] == date:
                        if previous == record:
                            return
                        if not overwrite:
                            raise ValueError('conflicting history for trade date')
                        lines[idx] = json.dumps(record, ensure_ascii=False, allow_nan=False)
                        self.path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
                        return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + '\n')


@dataclass(frozen=True)
class StrategySpec:
    name: str
    regime: object
    selector: object
    policy: object
    cost_bps: float = 20.0
    category: str = 'intraday'
    slots: tuple[str, ...] = ('0945', '1810')
    enabled: bool = True
    buy_quotes_attr: str = 'quotes_0945'
    sell_quotes_attr: str = 'quotes_0945'
    buy_before_sell: bool = False
    sell_on_new_signal: bool = False
    display_name: str = ''
    short_name: str = ''
    mail_slots: tuple[str, ...] = ('0946', '1810')
    sell_time_label: str = '09:45'
    data_needs: frozenset[str] = frozenset()
    uses_ice_gate: bool = False
    uses_sector_funnel: bool = False
    strict_buy_quotes: bool = False
    strict_execution_fallback: bool = False
    portfolio_sleeve: str = 'intraday'
    supports_dt_cooldown: bool = False
    conflict_switch_sell_quotes_attr: str | None = None
    conflict_switch_buy_quotes_attr: str | None = None
    max_exposure: float | None = None


class StrategyEngine:
    def __init__(self, spec, ledger, history_store=None):
        self.spec, self.ledger, self.history_store = spec, ledger, history_store

    def run_intraday(self, snapshot, *, drain_only=False):
        history = self.history_store.before(snapshot.trade_date) if self.history_store else []
        regime = self.spec.regime.detect(snapshot, history)
        original_exposure = regime.target_exposure
        if self.spec.max_exposure is not None:
            regime = replace(regime, target_exposure=min(regime.target_exposure, self.spec.max_exposure))
        selection = self.spec.selector.select(snapshot)
        buy_quotes = getattr(snapshot, self.spec.buy_quotes_attr)
        if self.spec.strict_buy_quotes:
            buy_quotes = buy_quotes if buy_quotes is not None else {}
        else:
            buy_quotes = buy_quotes or snapshot.quotes_0945
        sell_quotes = getattr(snapshot, self.spec.sell_quotes_attr)
        if not sell_quotes: sell_quotes = {} if self.spec.strict_buy_quotes else snapshot.quotes_0945
        buy_before_sell = self.spec.buy_before_sell
        if not drain_only and self.spec.sell_on_new_signal and original_exposure > 0 and selection.picks:
            sell_quotes = buy_quotes
            buy_before_sell = False
        conflict_switch = False
        if (not drain_only and self.spec.conflict_switch_sell_quotes_attr
                and self.spec.conflict_switch_buy_quotes_attr and regime.target_exposure > 0 and selection.picks):
            has_sellable = any(p.buy_date < snapshot.trade_date for p in self.ledger.positions)
            eq_before = self.ledger.cash + sum(p.qty * p.cost_basis for p in self.ledger.positions)
            if has_sellable and self.ledger.cash < regime.target_exposure * eq_before - 1e-6:
                conflict_switch = True
                sell_quotes = getattr(snapshot, self.spec.conflict_switch_sell_quotes_attr) or {}
                buy_quotes = getattr(snapshot, self.spec.conflict_switch_buy_quotes_attr) or {}
                buy_before_sell = False
        policy_snapshot = replace(snapshot, quotes_0945=sell_quotes)
        intents = self.spec.policy.plan(policy_snapshot, regime, selection, self.ledger.positions)
        if drain_only:
            intents = tuple(i for i in intents if i.side == 'SELL')
        execution_fallback = {} if self.spec.strict_execution_fallback else snapshot.quotes_0945
        executed = self.ledger.execute_intraday(snapshot.trade_date, intents, execution_fallback, buy_quotes=buy_quotes, sell_quotes=sell_quotes, buy_before_sell=buy_before_sell)
        if self.history_store:
            self.history_store.append({**snapshot.regime_raw, 'trade_date': snapshot.trade_date, 'time': '09:45'}, overwrite=True)
        names = {}
        for candidate in (*snapshot.candidates, *snapshot.auction_candidates, *snapshot.solo_vol3x_candidates, *snapshot.egc45_candidates, *snapshot.tfd45_candidates, *snapshot.tld_auction_candidates, *snapshot.lkl_space_candidates, *snapshot.lkl_break_candidates, *snapshot.cyb_space_1b_candidates):
            symbol = candidate.get('symbol') if isinstance(candidate, dict) else candidate.symbol
            name = candidate.get('name') if isinstance(candidate, dict) else candidate.name
            if symbol and name:
                names[symbol] = name
        regime_data = asdict(regime)
        if drain_only:
            regime_data.update(label='DRAIN_EXIT', target_exposure=0.0, reasons=['DRAIN_SELL_ONLY'])
        return {'strategy': self.spec.name, 'trade_date': snapshot.trade_date, 'regime': regime_data, 'selection': asdict(selection), 'intents': [asdict(i) for i in intents], 'execution': executed, 'stock_names': names, 'conflict_switch': conflict_switch}

    def run_eod(self, trade_date, close_prices):
        return self.ledger.mark_eod(trade_date, close_prices)


def all_strategy_specs():
    old = MainThemeNormalizedAccelSelector()
    specs = (StrategySpec('cyb_20cm_space_1b', CybSpace1bRegime(1.0, 0.5), CybSpace1bSelector(2, -2.0, 8.0, -2.0), SyncSwitchPortfolioPolicy(False), cost_bps=40.0, category='auction', slots=('0924', '0945', '1810'), enabled=False, buy_quotes_attr='quotes_0925_cyb', sell_quotes_attr='quotes_094500', buy_before_sell=True),
            StrategySpec('lkl_space_dragon', LklSpaceDragonRegime(1.0, 1.0), LklSpaceDragonSelector(1, 5.0), EodLuHoldPortfolioPolicy(), cost_bps=40.0, category='auction', slots=('0924', '0945', '1810'), enabled=False, buy_quotes_attr='quotes_0925_lkl', sell_quotes_attr='quotes_094500', buy_before_sell=True),
            StrategySpec('lkl_first_break_rebound', LklFirstBreakRegime(1.0, 1.0, 2), LklFirstBreakSelector(1), SyncSwitchPortfolioPolicy(False), cost_bps=40.0, category='auction', slots=('0924', '0945', '1810'), enabled=False, buy_quotes_attr='quotes_0925_lkl', sell_quotes_attr='quotes_094500', buy_before_sell=True),
            StrategySpec('tld_auction_lift', TldPoolTraumaRegime(1.0, 1.0, 30), TldAuctionLiftSelector(), SyncSwitchPortfolioPolicy(False), cost_bps=40.0, category='auction', slots=('0924', '0945', '1810'), enabled=False, buy_quotes_attr='quotes_0925_tld', sell_quotes_attr='quotes_094500', buy_before_sell=True),
            StrategySpec('egc45_expectation_gap', ExpectationGapCapacityRegime(), ExpectationGapCapacitySelector(), SyncSwitchPortfolioPolicy(), category='intraday', buy_quotes_attr='quotes_094545', sell_quotes_attr='quotes_094500', buy_before_sell=False, enabled=False, cost_bps=40.0),
            StrategySpec('tfd45_trend_dip', Tfd45Regime(), Tfd45Selector(), SyncSwitchPortfolioPolicy(), category='intraday', buy_quotes_attr='quotes_094545', sell_quotes_attr='quotes_094500', buy_before_sell=False, enabled=False, cost_bps=40.0),
            StrategySpec('egc45_evo_gated', ExpectationGapCapacityRegime(min_top5_net_yi=25.0, max_yhot_top3_45=5.0), ExpectationGapCapacitySelector(), SyncSwitchPortfolioPolicy(), category='intraday', buy_quotes_attr='quotes_094545', sell_quotes_attr='quotes_094500', buy_before_sell=False, enabled=False, cost_bps=40.0),
            StrategySpec('b1_low_pos20', MacroB1Regime(), LowPos20SectorSelector(), SyncSwitchPortfolioPolicy(), category='macro', enabled=False),
            StrategySpec('solo_vol3x_lift35', PrevWeatherSoloRegime(), SoloVol3xLift35Selector(), SyncSwitchPortfolioPolicy(), category='intraday', buy_quotes_attr='quotes_093505', sell_quotes_attr='quotes_094500', buy_before_sell=False, sell_on_new_signal=True, enabled=False),
            StrategySpec('b1_dual_green', MacroB1Regime(True, .30), LowPos20SectorSelector(prefer_up45_in_bear=True), SyncSwitchPortfolioPolicy()),
            StrategySpec('baseline_low_pos20', AlwaysOnBaselineRegime(), LowPos20SectorSelector(), SyncSwitchPortfolioPolicy(), category='baseline', enabled=False),
            StrategySpec('r2_b1_ice25_s6', MacroB1Regime(allow_bear_ice=True), LowPos20SectorSelector(), SyncSwitchPortfolioPolicy(), category='macro', enabled=False),
            StrategySpec('c6_300_ice_pos20_top5', BearIceRegime(), ChiNextIceBigDropSelector(), SyncSwitchPortfolioPolicy(), category='auction', buy_quotes_attr='quotes_093005', buy_before_sell=True),
            StrategySpec('c6_ice_low_vol_45', BearIceRegime(), ExtremeIceLowVol45Selector(), SyncSwitchPortfolioPolicy(), category='intraday', buy_quotes_attr='quotes_094500', sell_quotes_attr='quotes_094500', enabled=False),
            StrategySpec('theme_peer_relay_0925', AuctionAlwaysOnRegime(), ThemePeerRelay0925Selector(), SyncSwitchPortfolioPolicy(False), category='auction', buy_quotes_attr='quotes_093005', sell_quotes_attr='quotes_094500', buy_before_sell=True, enabled=False),
            StrategySpec('theme_funnel_1b2b_0925', AuctionAlwaysOnRegime(), ThemeFunnel1B2B0925Selector(), SyncSwitchPortfolioPolicy(True), category='auction', buy_quotes_attr='quotes_093005', sell_quotes_attr='quotes_094500', buy_before_sell=True, enabled=False),
            StrategySpec('dt_s3_seat_follow', AuctionAlwaysOnRegime(.5, .5), DragonTigerSeatSelector(), SyncSwitchPortfolioPolicy(), category='auction', buy_quotes_attr='quotes_093005', sell_quotes_attr='quotes_094500', buy_before_sell=True),
            StrategySpec('v1_h3_cont_2m', AuctionAlwaysOnRegime(), HighPosAuctionContSelector(), SyncSwitchPortfolioPolicy(), category='auction', buy_quotes_attr='quotes_093205', sell_quotes_attr='quotes_093130', enabled=False),
            StrategySpec('sym_3b_res_auc_pos', AuctionAlwaysOnRegime(), SymbioticResonanceSelector(True), SyncSwitchPortfolioPolicy(), category='auction', buy_quotes_attr='quotes_093005', sell_quotes_attr='quotes_093130', buy_before_sell=True, enabled=False),
            StrategySpec('sym_succ_auc_pos', AuctionAlwaysOnRegime(), ThemeSuccessionResonanceSelector(), SyncSwitchPortfolioPolicy(), category='auction', buy_quotes_attr='quotes_093005', sell_quotes_attr='quotes_093130', buy_before_sell=True, enabled=False),
            StrategySpec('sym_vol_clean_res', AuctionAlwaysOnRegime(), SymbioticResonanceSelector(), SyncSwitchPortfolioPolicy(), category='auction', buy_quotes_attr='quotes_093005', sell_quotes_attr='quotes_094500', buy_before_sell=True, enabled=False),
            StrategySpec('solo_shd_break_pos', AuctionAlwaysOnRegime(), SoloUpperShadowBreakoutSelector(), SyncSwitchPortfolioPolicy(True), category='auction', buy_quotes_attr='quotes_093005', sell_quotes_attr='quotes_093130', buy_before_sell=True, enabled=False),
            StrategySpec('main_a_p2', WeatherSoloRegime(), old, SyncSwitchPortfolioPolicy(), enabled=False),
            StrategySpec('main_a_p2_lu_hold', WeatherSoloRegime(), old, SyncSwitchPortfolioPolicy(True), enabled=False))
    return tuple(replace(spec, **_metadata(spec.name)) for spec in specs)


def default_strategy_specs():
    return tuple(spec for spec in all_strategy_specs() if spec.enabled)


def resolve_strategy_specs(config_path=None):
    cfg = load_strategies_config(config_path)
    has_config = bool(config_path and Path(config_path).exists())
    return tuple(_with_max_exposure(spec, cfg) for spec in all_strategy_specs()
                 if is_strategy_enabled(spec.name, cfg, False if has_config else spec.enabled))


def _with_max_exposure(spec, cfg):
    entry = cfg.get(spec.name, {})
    if not isinstance(entry, dict):
        return spec
    params = entry.get('params', {})
    if not isinstance(params, dict):
        raise ValueError(f'{spec.name}: params must be an object')
    value = entry.get('max_exposure', params.get('max_exposure'))
    if value is not None:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError(f'{spec.name}: invalid max_exposure')
        value = float(value)
    return replace(spec, max_exposure=value)

# Describes the existing adapter and mail paths for later integration.
_LKL = {'lkl_space_dragon', 'lkl_first_break_rebound', 'cyb_20cm_space_1b'}
_NAMES = {
    'cyb_20cm_space_1b': ('创业板20cm首板破局(09:25买)', '创业板首板破局'),
    'lkl_space_dragon': ('龙空龙·换代真龙(09:25买)', '换代真龙'),
    'lkl_first_break_rebound': ('龙空龙·高标首断反核(09:25买)', '首断反核'),
    'tld_auction_lift': ('屠龙刀水上竞价反核(池≤30+创伤记忆)', '屠龙刀竞价'),
    'egc45_expectation_gap': ('题材预期差容量双模(09:45买)', '预期差容量'),
    'tfd45_trend_dip': ('趋势分歧低吸(09:45买)', '强趋势分歧'),
    'egc45_evo_gated': ('题材预期差演化门控对照(09:45买)', '预期差演化门控'),
    'b1_low_pos20': ('牛市低位板块(09:45买)', '牛市低位'),
    'solo_vol3x_lift35': ('新独秀放量(09:35买)', '新独秀35'),
    'b1_dual_green': ('牛熊双模快打(09:45买)', '双模绿灯'),
    'baseline_low_pos20': ('无门控低位对照(09:45买)', '无门控'),
    'r2_b1_ice25_s6': ('牛市+极冰抄底(09:45买)', '极冰抄底'),
    'c6_300_ice_pos20_top5': ('冰点20cm大跌抄底(09:30买)', '冰点'),
    'c6_ice_low_vol_45': ('极冰企稳(09:45买)', '极冰企稳'),
    'theme_peer_relay_0925': ('竞价同伴共振接力', '竞价同伴共振接力'),
    'theme_funnel_1b2b_0925': ('漏斗首板二板多因子', '漏斗首板二板多因子'),
    'dt_s3_seat_follow': ('龙虎榜优质席位跟随(09:30买)', '龙虎榜'),
    'v1_h3_cont_2m': ('高位竞价开盘2分续强(09:32买)', 'V1'),
    'sym_3b_res_auc_pos': ('3B龙头共生首板高开(09:30买)', '3B共生'),
    'sym_succ_auc_pos': ('题材身位继承与卡位共振(09:30买)', '身位卡位'),
    'sym_vol_clean_res': ('3B龙头缩量首板共振(09:30买)', '3B缩量'),
    'solo_shd_break_pos': ('主板独秀上影突破(09:30买)', '独秀突破'),
    'main_a_p2': ('main_a_p2', '主线A2'),
    'main_a_p2_lu_hold': ('main_a_p2_lu_hold', '主线A2锁'),
}
_SECTOR = {'b1_low_pos20', 'b1_dual_green', 'baseline_low_pos20', 'r2_b1_ice25_s6', 'main_a_p2', 'main_a_p2_lu_hold'}
_ICE = {'c6_300_ice_pos20_top5', 'c6_ice_low_vol_45', 'r2_b1_ice25_s6'}
_THEME = {'theme_peer_relay_0925', 'theme_funnel_1b2b_0925'}
_RESONANCE = {'sym_3b_res_auc_pos', 'sym_succ_auc_pos', 'sym_vol_clean_res', 'solo_shd_break_pos'}
_PREOPEN = _THEME | _RESONANCE | {'c6_300_ice_pos20_top5', 'dt_s3_seat_follow'}


def _metadata(name):
    needs = set()
    if name in _LKL: needs.update(('lkl_auction', 't4500'))
    if name == 'tld_auction_lift': needs.update(('tld_auction', 't4500'))
    if name in {'egc45_expectation_gap', 'egc45_evo_gated', 'tfd45_trend_dip'}: needs.update(('plate_members', 't4500', 'egc45', 't4545'))
    if name in _SECTOR: needs.add('plate_members')
    if name in _PREOPEN or name == 'v1_h3_cont_2m': needs.add('auction')
    if name in _THEME: needs.update(('theme_auction', 'plate_members'))
    if name in _RESONANCE: needs.add('resonance')
    if name in _RESONANCE or name == 'v1_h3_cont_2m': needs.add('prev_t25')
    if name == 'solo_vol3x_lift35': needs.update(('solo_vol3x', 't3505', 't4500'))
    if name in _PREOPEN: needs.add('t3005')
    if name in {'v1_h3_cont_2m', 'sym_3b_res_auc_pos', 'sym_succ_auc_pos', 'solo_shd_break_pos'}: needs.add('t3130')
    if name == 'v1_h3_cont_2m': needs.update(('t32', 't3205'))
    if name in _THEME | {'dt_s3_seat_follow', 'sym_vol_clean_res', 'c6_ice_low_vol_45'}: needs.add('t4500')
    display, short = _NAMES[name]
    return dict(display_name=display, short_name=short,
                portfolio_sleeve='morning' if name == 'tld_auction_lift' or name in _LKL or name in _PREOPEN or name in {'v1_h3_cont_2m', 'solo_vol3x_lift35'} else 'intraday',
                supports_dt_cooldown=name == 'dt_s3_seat_follow',
                mail_slots=(('0924', '0946', '1810') if name == 'tld_auction_lift' or name in _LKL else ('0926', '0946', '1810') if name in _PREOPEN else ('0932', '0946', '1810') if name == 'v1_h3_cont_2m' else ('0946', '1810')),
                sell_time_label='09:31:30' if name in {'v1_h3_cont_2m', 'sym_3b_res_auc_pos', 'sym_succ_auc_pos', 'solo_shd_break_pos'} else '09:45',
                data_needs=frozenset(needs), uses_ice_gate=name in _ICE, uses_sector_funnel=name in _SECTOR,
                strict_buy_quotes=name in _LKL | {'c6_ice_low_vol_45', 'solo_vol3x_lift35', 'tld_auction_lift'},
                strict_execution_fallback=name in _LKL | {'solo_vol3x_lift35', 'tld_auction_lift'})


def spec_by_name():
    return {spec.name: spec for spec in all_strategy_specs()}


def load_strategies_config(config_path=None):
    if not config_path or not Path(config_path).exists():
        return {}
    cfg = json.loads(Path(config_path).read_text(encoding='utf-8'))
    if not isinstance(cfg, dict):
        raise ValueError('strategies config must be a JSON object')
    return cfg


def strategy_run_mode(name, cfg, default_enabled=False):
    if name not in cfg:
        return 'on' if default_enabled else 'off'
    value = cfg[name]
    if isinstance(value, str) and value.strip().lower() == 'drain':
        return 'drain'
    if isinstance(value, dict):
        if any(str(value.get(key) or '').strip().lower() == 'drain' for key in ('mode', 'enabled')):
            return 'drain'
        return 'on' if bool(value.get('enabled')) else 'off'
    return 'on' if bool(value) else 'off'


def is_strategy_enabled(name, cfg, default=False):
    return strategy_run_mode(name, cfg, default) == 'on'


def is_strategy_email_enabled(name, cfg, default_enabled=False, *, allow_drain=False):
    mode = strategy_run_mode(name, cfg, default_enabled)
    if mode != 'on' and not (allow_drain and mode == 'drain'):
        return False
    value = cfg.get(name)
    email = value.get('email') if isinstance(value, dict) else None
    return email if isinstance(email, bool) else True


def _saved_state(shadow_dir, name):
    path = Path(shadow_dir) / f'{name}.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def load_tld_trauma_store(shadow_dir):
    path = Path(shadow_dir) / 'tld_trauma_state.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'state': 'ON', 'events': []}


def save_tld_trauma_store(shadow_dir, store):
    path = Path(shadow_dir) / 'tld_trauma_state.json'
    temp = path.with_suffix('.json.tmp')
    temp.write_text(json.dumps(store, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    temp.replace(path)


def has_open_positions(shadow_dir, name):
    return bool((_saved_state(shadow_dir, name).get('ledger') or {}).get('positions'))


def state_traded_on(shadow_dir, name, trade_date):
    return _saved_state(shadow_dir, name).get('last_trade_date') == trade_date


def resolve_drain_strategy_specs(config_path, shadow_dir, trade_date=None):
    if not config_path or not Path(config_path).exists() or not shadow_dir:
        return ()
    cfg = load_strategies_config(config_path)
    return tuple(_with_max_exposure(s, cfg) for s in all_strategy_specs() if strategy_run_mode(s.name, cfg) == 'drain'
                 and (has_open_positions(shadow_dir, s.name) or (trade_date and state_traded_on(shadow_dir, s.name, trade_date))))


def resolve_unified_config(cfg=None, enabled_names=None):
    from .unified_portfolio import B1, C6, DT, UNIFIED_PORTFOLIO_NAME, UnifiedPortfolioConfig
    cfg = {} if cfg is None else cfg
    entry = cfg.get(UNIFIED_PORTFOLIO_NAME, {})
    entry = entry if isinstance(entry, dict) else {}
    pillars = entry.get('pillars', (C6, DT, B1))
    if not isinstance(pillars, (list, tuple)):
        raise ValueError('pillars must be a list of strategy names')
    valid_names = set(spec_by_name())
    pillars = tuple(dict.fromkeys(p for p in pillars if isinstance(p, str) and p in valid_names))
    active = tuple(p for p in pillars if enabled_names is None or p in enabled_names)
    params = entry.get('params', {})
    if not isinstance(params, dict):
        raise ValueError('params must be an object')
    allowed = {'morning_cap', 'single_stock_cap', 'b1_bear_green_cap', 'b1_bull_cap', 'dt_cooldown', 'cost_bps'}
    values = {}
    for key, value in params.items():
        if key not in allowed:
            continue
        if key == 'dt_cooldown':
            if not isinstance(value, bool):
                raise ValueError('dt_cooldown must be boolean')
        elif isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 or (key != 'cost_bps' and value > 1) or (key == 'cost_bps' and value >= 20000):
            raise ValueError(f'invalid unified parameter: {key}')
        values[key] = value
    return is_strategy_enabled(UNIFIED_PORTFOLIO_NAME, cfg), UnifiedPortfolioConfig(pillars=active, **values), active


def resolve_router_configs(cfg=None, active_spec_names=None):
    from .unified_portfolio import (ROUTER_V1_0_NAME, ROUTER_V1_1_NAME, ROUTER_V2_0_NAME,
                                    RouterPortfolioConfig, RouterV2PortfolioConfig)
    cfg = {} if cfg is None else cfg
    result = {}
    valid_names = set(spec_by_name())
    for name, inertia in ((ROUTER_V1_0_NAME, False), (ROUTER_V1_1_NAME, True), (ROUTER_V2_0_NAME, None)):
        cls = RouterV2PortfolioConfig if name == ROUTER_V2_0_NAME else RouterPortfolioConfig
        numeric = set(cls.__dataclass_fields__) - {'portfolio_name', 'use_inertia', 'pillars'}
        entry = cfg.get(name, {})
        entry = entry if isinstance(entry, dict) else {}
        pillars = entry.get('pillars', cls().pillars)
        if not isinstance(pillars, (tuple, list)):
            raise ValueError('pillars must be a list of strategy names')
        pillars = tuple(dict.fromkeys(p for p in pillars if isinstance(p, str) and p in valid_names and (active_spec_names is None or p in active_spec_names)))
        params = entry.get('params', {})
        if not isinstance(params, dict):
            raise ValueError('params must be an object')
        values = {}
        for key, value in params.items():
            if key == 'use_inertia' and inertia is not None:
                if not isinstance(value, bool):
                    raise ValueError('use_inertia must be boolean')
            elif key in numeric:
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 or (key.endswith('_cap') and value > 1) or (key == 'cost_bps' and value >= 20000):
                    raise ValueError(f'invalid router parameter: {key}')
            else:
                continue
            values[key] = value
        if inertia is not None:
            values.setdefault('use_inertia', inertia)
        result[name] = (is_strategy_enabled(name, cfg), cls(portfolio_name=name, pillars=pillars, **values), pillars)
    return result
