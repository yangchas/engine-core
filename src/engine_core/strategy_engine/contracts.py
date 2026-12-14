"""Contracts between independent strategy components."""
from dataclasses import dataclass
from typing import Any, Mapping, Protocol


@dataclass(frozen=True)
class MarketSnapshot:
    trade_date: str
    prior_trade_date: str
    asof_ts: str
    regime_raw: Mapping[str, Any]
    themes: Any
    candidates: Any
    quotes_0945: Mapping[str, Any]
    eod_close: Any = None
    source_metadata: Any = None

    quotes_094500: Mapping[str, Any] | None = None
    quotes_093005: Mapping[str, Any] | None = None
    quotes_093130: Mapping[str, Any] | None = None
    quotes_093205: Mapping[str, Any] | None = None
    auction_candidates: Any = ()
    resonance_candidates: Any = ()
    quotes_093505: Mapping[str, Any] | None = None
    solo_vol3x_candidates: Any = ()
    quotes_094545: Mapping[str, Any] | None = None
    tfd45_candidates: Any = ()
    egc45_candidates: Any = ()
    egc45_meta: Mapping[str, Any] | None = None

    tld_auction_candidates: Any = ()
    tld_meta: Mapping[str, Any] | None = None
    quotes_0925_tld: Mapping[str, Any] | None = None
    quotes_093005_tld: Mapping[str, Any] | None = None
    lkl_space_candidates: Any = ()
    lkl_break_candidates: Any = ()
    cyb_space_1b_candidates: Any = ()
    quotes_0925_cyb: Mapping[str, Any] | None = None
    lkl_meta: Mapping[str, Any] | None = None
    quotes_0925_lkl: Mapping[str, Any] | None = None

    def __post_init__(self):
        if self.prior_trade_date >= self.trade_date or self.asof_ts[:10] != self.trade_date:
            raise ValueError('snapshot dates violate as-of ordering')


@dataclass(frozen=True)
class RegimeDecision:
    label: str
    target_exposure: float
    max_single_weight: float
    metrics: Mapping[str, Any]
    reasons: tuple

    def __post_init__(self):
        if self.label not in ('WARM_SOLO', 'COLD_SOLO', 'CROWDED', 'RED', 'WARM', 'COLD', 'BULL', 'BULL_EMERGENCY_EXIT', 'BEAR_CASH', 'BEAR_GREEN', 'BASELINE_ON', 'BEAR_ICE', 'AUCTION_ON', 'EGC45_ON', 'EGC45_OFF', 'TFD45_ON', 'TFD45_OFF', 'TLD_ON', 'TLD_OFF', 'LKL_A_ON', 'LKL_A_OFF', 'LKL_B_ON', 'LKL_B_OFF', 'CYB_1B_ON', 'CYB_1B_OFF'):
            raise ValueError('invalid regime label')


@dataclass(frozen=True)
class StockCandidate:
    symbol: str
    name: str
    theme: str
    ret_25: float
    ret_45: float
    intraday_pos_45: float
    amt_45_yuan: float
    ask1: float
    av1: float
    prev_streak: int
    prev_broken: int


@dataclass(frozen=True)
class SelectionResult:
    themes: tuple
    picks: tuple
    funnel_counts: Mapping[str, int]
    theme_details: tuple[dict, ...] = ()
    evidence: tuple[dict, ...] = ()


@dataclass(frozen=True)
class OrderIntent:
    side: str
    symbol: str
    target_weight: float = 0.0
    price: float | None = None
    reason: str = ''

    def __post_init__(self):
        if self.side not in ('BUY', 'SELL'):
            raise ValueError('invalid order side')


@dataclass(frozen=True)
class Position:
    symbol: str
    qty: float
    cost_basis: float
    buy_date: str
    batch_id: str


class RegimeDetector(Protocol):
    def detect(self, snapshot: MarketSnapshot, history=()) -> RegimeDecision: ...


class StockSelector(Protocol):
    def select(self, snapshot: MarketSnapshot) -> SelectionResult: ...


class PortfolioPolicy(Protocol):
    def plan(self, snapshot: MarketSnapshot, regime: RegimeDecision, selection: SelectionResult, positions) -> tuple[OrderIntent, ...]: ...
