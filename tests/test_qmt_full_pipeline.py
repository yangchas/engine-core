from engine_core.execution.order_router import intents_from_router_decision
import os
import json
from unittest.mock import mock_open
import pytest

from engine_core.execution import cli

from engine_core.strategy_engine.adapters import load_live_lkl_0924_inputs, load_live_tld_0924_inputs
from engine_core.strategy_engine.engine import load_strategies_config, resolve_router_configs
from engine_core.strategy_engine.unified_portfolio import build_router_v2_auction_0924_decision


def test_wave_accepts_empty_decision():
    assert intents_from_router_decision({}, wave='intraday') == []


def test_strategy_route_contract(monkeypatch, capsys):
    from dataclasses import dataclass
    @dataclass
    class Plan:
        orders: tuple = ()
    class Client:
        def __init__(self, **kwargs): pass
        def positions(self): return []
        def assets(self): return {}
    class Router:
        def __init__(self, *args, **kwargs): pass
        def execute_plan(self, *args, **kwargs): return {'preview': []}
    monkeypatch.setattr('pathlib.Path.open', mock_open(read_data='{"trade_date":"2026-12-15"}\n'))
    monkeypatch.setattr(cli, 'QMTClient', Client)
    monkeypatch.setattr(cli, 'QMTExecutionRouter', Router)
    monkeypatch.setattr(cli, 'build_order_plan', lambda *args, **kwargs: Plan())
    assert cli.main(['route-from-strategy', '--clock', '09:48:30']) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['contract'] == 1
    assert result['status'] == 'ok'
    assert result['plan'] == {'orders': []}
    assert result['preview'] == []


def test_strategy_live_failure_contract(monkeypatch, capsys):
    monkeypatch.setattr(cli, '_send_alert', lambda reason: None)
    # Raise before parsing a decision without contacting a gateway or sending mail.
    monkeypatch.setattr('pathlib.Path.open', lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError('secret-token')))
    assert cli.main(['--db', ':memory:', 'route-from-strategy', '--clock', '09:48:30',
                     '--live-arm', '--expected-account', 'test', '--alert-on-fail']) == 1
    output = capsys.readouterr()
    result = json.loads(output.out)
    assert result['contract'] == 1
    assert result['status'] == 'failed'
    assert result['detail']
    assert 'secret-token' not in output.out + output.err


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
