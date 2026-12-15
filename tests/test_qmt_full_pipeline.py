from engine_core.execution.order_router import intents_from_router_decision
import os
import pytest

from engine_core.strategy_engine.adapters import load_live_lkl_0924_inputs, load_live_tld_0924_inputs
from engine_core.strategy_engine.engine import load_strategies_config, resolve_router_configs
from engine_core.strategy_engine.unified_portfolio import build_router_v2_auction_0924_decision


def test_wave_accepts_empty_decision():
    assert intents_from_router_decision({}, wave='intraday') == []


@pytest.mark.live
def test_live_auction_decision_respects_caps_and_waves():
    root = '/home/exedev/core-data/shadow_strategies'
    day = '2026-12-15'
    config = resolve_router_configs(load_strategies_config(root + '/strategies.json'))['router_v2_0_sharp']
    lkl = load_live_lkl_0924_inputs(day, os.environ['TD_CONFIG'], root, require_email=False)
    tld = load_live_tld_0924_inputs(day, os.environ['TD_CONFIG'], root, require_email=False)
    decision = build_router_v2_auction_0924_decision(day, config, lkl, tld)
    buys = [i for i in decision['intents'] if i['side'] == 'BUY']
    assert buys
    assert len({i['symbol'] for i in buys}) == len(buys)
    assert sum(i['target_weight'] for i in buys) <= min(config[1].morning_cap, config[1].total_cap) + 1e-9
    assert len([i for i in intents_from_router_decision(decision, wave='auction') if i.side == 'BUY']) == len(buys)
    assert all(i.side != 'BUY' for i in intents_from_router_decision(decision, wave='intraday'))
    disabled = build_router_v2_auction_0924_decision(day, (False, config[1]), lkl, tld)
    assert disabled['intents'] == []
