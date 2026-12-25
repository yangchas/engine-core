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


@pytest.mark.parametrize('pending', [False, True])
def test_live_mixed_refreshes_cash_after_terminal_sell(monkeypatch, capsys, pending):
    from datetime import date
    events = []
    decision = {'trade_date': date.today().isoformat(), 'intents': [{'side': 'SELL', 'symbol': '600000'}],
                'execution': {'trades': [{'side': 'BUY', 'symbol': '600010', 'target_weight': .5, 'price': 2}]}}
    class Client:
        def __init__(self, **kwargs): self.cash = 3317
        def positions(self):
            events.append('positions')
            return {'account': 'test', 'positions': [{'code': '600000.SH', 'available': 100}]}
        def assets(self):
            events.append(('assets', self.cash))
            return {'account': 'test', 'assets': {'available_cash': self.cash, 'total_assets': 100000}}
        def order_status(self, rid):
            events.append(('poll', rid))
            self.cash = 44233
            return {'broker_orders': [{'status_code': '50' if pending else '56'}]}
    class Router:
        def __init__(self, client, *args, **kwargs): self.client = client
        def execute_plan(self, plan, **kwargs):
            side = 's' if plan.sell_orders else 'b'
            events.append(('execute', side, plan.summary['available_cash']))
            return {'dry_run': False, 'payloads': [{'request_id': side}], 'responses': [side]}
    monkeypatch.setattr('pathlib.Path.open', mock_open(read_data=json.dumps(decision)))
    monkeypatch.setattr(cli, 'QMTClient', Client)
    monkeypatch.setattr(cli, 'QMTExecutionRouter', Router)
    wait = cli._wait_for_sell_settlement
    clock = [0.0]
    def bounded_wait(client, ids):
        def sleep(seconds): clock[0] += seconds
        wait(client, ids, timeout_seconds=3, poll_interval=1.5, sleep_fn=sleep, monotonic_fn=lambda: clock[0])
    monkeypatch.setattr(cli, '_wait_for_sell_settlement', bounded_wait)
    assert cli.main(['--db', ':memory:', 'route-from-strategy', '--clock', '09:48:30', '--live-arm', '--expected-account', 'test']) == 0
    result = json.loads(capsys.readouterr().out)
    assert events.index(('execute', 's', 3317.0)) < events.index(('poll', 's')) < events.index(('execute', 'b', 44233.0))
    assert result['plan']['summary']['available_cash'] == 44233
    assert result['plan']['buy_baskets'][0][0]['command'] == '23010000'
    assert result['responses'] == ['s', 'b']
    assert clock[0] == (3 if pending else 0)


@pytest.mark.parametrize('live,sides', [(False, ('SELL', 'BUY')), (True, ('SELL',)), (True, ('BUY',))])
def test_single_stage_for_dry_run_and_single_side(monkeypatch, capsys, live, sides):
    from datetime import date
    from engine_core.execution.position_manager import ExecutionIntent
    calls = []
    class Client:
        def __init__(self, **kwargs): pass
        def positions(self): return {'account': 'test', 'positions': [{'code': '600000.SH', 'available': 100}]}
        def assets(self): return {'account': 'test', 'assets': {'available_cash': 10000, 'total_assets': 10000}}
    class Router:
        def __init__(self, *args, **kwargs): pass
        def execute_plan(self, plan, **kwargs):
            calls.append(plan)
            return {'dry_run': not live, 'payloads': []}
    monkeypatch.setattr('pathlib.Path.open', mock_open(read_data=json.dumps({'trade_date': date.today().isoformat()})))
    monkeypatch.setattr(cli, 'QMTClient', Client)
    monkeypatch.setattr(cli, 'QMTExecutionRouter', Router)
    monkeypatch.setattr(cli, 'intents_from_router_decision', lambda *a, **k: [ExecutionIntent(side, '600000', .2) for side in sides])
    monkeypatch.setattr(cli, '_wait_for_sell_settlement', lambda *a: pytest.fail('unexpected wait'))
    args = ['--db', ':memory:', 'route-from-strategy', '--clock', '09:48:30']
    if live: args += ['--live-arm', '--expected-account', 'test']
    assert cli.main(args) == 0
    assert len(calls) == 1
    assert json.loads(capsys.readouterr().out)['status'] == 'ok'


def test_sell_wait_timeout_and_transient_errors():
    class Clock:
        now = 0
        def monotonic(self): return self.now
        def sleep(self, seconds): self.now += seconds
    class Client:
        calls = 0
        def order_status(self, request_id):
            self.calls += 1
            if self.calls == 1: raise OSError('transient')
            return {'broker_orders': [{'status_code': '50'}]}
    clock, client = Clock(), Client()
    cli._wait_for_sell_settlement(client, ['s'], timeout_seconds=3, poll_interval=1.5,
                                  sleep_fn=clock.sleep, monotonic_fn=clock.monotonic)
    assert clock.now == 3
    assert client.calls == 2
