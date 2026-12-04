"""Composition and dated rolling history."""
from dataclasses import asdict, dataclass, replace
import json
from pathlib import Path
from .regime import WeatherSoloRegime, PrevWeatherSoloRegime, MacroB1Regime, AlwaysOnBaselineRegime, BearIceRegime, AuctionAlwaysOnRegime
from .selector import MainThemeNormalizedAccelSelector, LowPos20SectorSelector, ChiNextIceBigDropSelector, HighPosAuctionContSelector, DragonTigerSeatSelector, ExtremeIceLowVol45Selector, SoloVol3xLift35Selector, ThemePeerRelay0925Selector, ThemeFunnel1B2B0925Selector
from .portfolio import SyncSwitchPortfolioPolicy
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


class StrategyEngine:
    def __init__(self, spec, ledger, history_store=None):
        self.spec, self.ledger, self.history_store = spec, ledger, history_store

    def run_intraday(self, snapshot):
        history = self.history_store.before(snapshot.trade_date) if self.history_store else []
        regime = self.spec.regime.detect(snapshot, history)
        selection = self.spec.selector.select(snapshot)
        buy_quotes = getattr(snapshot, self.spec.buy_quotes_attr)
        if self.spec.name in ('c6_ice_low_vol_45', 'solo_vol3x_lift35'):
            buy_quotes = buy_quotes if buy_quotes is not None else {}
        else:
            buy_quotes = buy_quotes or snapshot.quotes_0945
        sell_quotes = getattr(snapshot, self.spec.sell_quotes_attr)
        if sell_quotes is None: sell_quotes = {} if self.spec.name in ('c6_ice_low_vol_45', 'solo_vol3x_lift35') else snapshot.quotes_0945
        buy_before_sell = self.spec.buy_before_sell
        if self.spec.sell_on_new_signal and regime.target_exposure > 0 and selection.picks:
            sell_quotes = buy_quotes
            buy_before_sell = False
        policy_snapshot = replace(snapshot, quotes_0945=sell_quotes)
        intents = self.spec.policy.plan(policy_snapshot, regime, selection, self.ledger.positions)
        execution_fallback = {} if self.spec.name == 'solo_vol3x_lift35' else snapshot.quotes_0945
        executed = self.ledger.execute_intraday(snapshot.trade_date, intents, execution_fallback, buy_quotes=buy_quotes, sell_quotes=sell_quotes, buy_before_sell=buy_before_sell)
        if self.history_store:
            self.history_store.append({**snapshot.regime_raw, 'trade_date': snapshot.trade_date, 'time': '09:45'}, overwrite=True)
        names = {}
        for candidate in (*snapshot.candidates, *snapshot.auction_candidates, *snapshot.solo_vol3x_candidates):
            symbol = candidate.get('symbol') if isinstance(candidate, dict) else candidate.symbol
            name = candidate.get('name') if isinstance(candidate, dict) else candidate.name
            if symbol and name:
                names[symbol] = name
        return {'strategy': self.spec.name, 'trade_date': snapshot.trade_date, 'regime': asdict(regime), 'selection': asdict(selection), 'intents': [asdict(i) for i in intents], 'execution': executed, 'stock_names': names}

    def run_eod(self, trade_date, close_prices):
        return self.ledger.mark_eod(trade_date, close_prices)


def all_strategy_specs():
    old = MainThemeNormalizedAccelSelector()
    return (StrategySpec('b1_low_pos20', MacroB1Regime(), LowPos20SectorSelector(), SyncSwitchPortfolioPolicy(), category='macro'),
            StrategySpec('solo_vol3x_lift35', PrevWeatherSoloRegime(), SoloVol3xLift35Selector(), SyncSwitchPortfolioPolicy(), category='intraday', buy_quotes_attr='quotes_093505', sell_quotes_attr='quotes_094500', buy_before_sell=False, sell_on_new_signal=True, enabled=False),
            StrategySpec('b1_dual_green', MacroB1Regime(True, .30), LowPos20SectorSelector(prefer_up45_in_bear=True), SyncSwitchPortfolioPolicy()),
            StrategySpec('baseline_low_pos20', AlwaysOnBaselineRegime(), LowPos20SectorSelector(), SyncSwitchPortfolioPolicy(), category='baseline', enabled=False),
            StrategySpec('r2_b1_ice25_s6', MacroB1Regime(allow_bear_ice=True), LowPos20SectorSelector(), SyncSwitchPortfolioPolicy(), category='macro'),
            StrategySpec('c6_300_ice_pos20_top5', BearIceRegime(), ChiNextIceBigDropSelector(), SyncSwitchPortfolioPolicy(), category='auction', buy_quotes_attr='quotes_093005', buy_before_sell=True),
            StrategySpec('c6_ice_low_vol_45', BearIceRegime(), ExtremeIceLowVol45Selector(), SyncSwitchPortfolioPolicy(), category='intraday', buy_quotes_attr='quotes_094500', sell_quotes_attr='quotes_094500'),
            StrategySpec('theme_peer_relay_0925', AuctionAlwaysOnRegime(), ThemePeerRelay0925Selector(), SyncSwitchPortfolioPolicy(False), category='auction', buy_quotes_attr='quotes_093005', sell_quotes_attr='quotes_094500', buy_before_sell=True, enabled=False),
            StrategySpec('theme_funnel_1b2b_0925', AuctionAlwaysOnRegime(), ThemeFunnel1B2B0925Selector(), SyncSwitchPortfolioPolicy(True), category='auction', buy_quotes_attr='quotes_093005', sell_quotes_attr='quotes_094500', buy_before_sell=True, enabled=False),
            StrategySpec('dt_s3_seat_follow', AuctionAlwaysOnRegime(.5, .5), DragonTigerSeatSelector(), SyncSwitchPortfolioPolicy(), category='auction', buy_quotes_attr='quotes_093005', sell_quotes_attr='quotes_094500', buy_before_sell=True, enabled=False),
            StrategySpec('v1_h3_cont_2m', AuctionAlwaysOnRegime(), HighPosAuctionContSelector(), SyncSwitchPortfolioPolicy(), category='auction', buy_quotes_attr='quotes_093205', sell_quotes_attr='quotes_093130'),
            StrategySpec('sym_3b_res_auc_pos', AuctionAlwaysOnRegime(), SymbioticResonanceSelector(True), SyncSwitchPortfolioPolicy(), category='auction', buy_quotes_attr='quotes_093005', sell_quotes_attr='quotes_093130', buy_before_sell=True, enabled=False),
            StrategySpec('sym_succ_auc_pos', AuctionAlwaysOnRegime(), ThemeSuccessionResonanceSelector(), SyncSwitchPortfolioPolicy(), category='auction', buy_quotes_attr='quotes_093005', sell_quotes_attr='quotes_093130', buy_before_sell=True, enabled=False),
            StrategySpec('sym_vol_clean_res', AuctionAlwaysOnRegime(), SymbioticResonanceSelector(), SyncSwitchPortfolioPolicy(), category='auction', buy_quotes_attr='quotes_093005', sell_quotes_attr='quotes_094500', buy_before_sell=True, enabled=False),
            StrategySpec('solo_shd_break_pos', AuctionAlwaysOnRegime(), SoloUpperShadowBreakoutSelector(), SyncSwitchPortfolioPolicy(True), category='auction', buy_quotes_attr='quotes_093005', sell_quotes_attr='quotes_093130', buy_before_sell=True, enabled=True),
            StrategySpec('main_a_p2', WeatherSoloRegime(), old, SyncSwitchPortfolioPolicy(), enabled=False),
            StrategySpec('main_a_p2_lu_hold', WeatherSoloRegime(), old, SyncSwitchPortfolioPolicy(True), enabled=False))


def default_strategy_specs():
    return tuple(spec for spec in all_strategy_specs() if spec.enabled)


def resolve_strategy_specs(config_path=None):
    specs = all_strategy_specs()
    if not config_path or not Path(config_path).exists():
        return tuple(spec for spec in specs if spec.enabled)
    cfg = json.loads(Path(config_path).read_text(encoding='utf-8'))
    if not isinstance(cfg, dict):
        raise ValueError('strategies config must be a JSON object')
    active = []
    for spec in specs:
        if spec.name in cfg:
            val = cfg[spec.name]
            enabled = bool(val.get('enabled')) if isinstance(val, dict) else bool(val)
        else:
            enabled = spec.enabled
        if enabled:
            active.append(spec)
    return tuple(active)
