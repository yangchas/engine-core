from pathlib import Path

import pytest

pytestmark = pytest.mark.redteam


def test_v1_open_disabled_status_is_ok(monkeypatch):
    from types import SimpleNamespace
    from engine_core.strategy_engine import cli
    monkeypatch.setattr(cli, 'load_live_v1_open_inputs', lambda *args: {
        'status': 'ready', 'v1_enabled': False, 'email_enabled': False})
    args = SimpleNamespace(td_config=None, shadow_dir=None, stock_static=None)
    result = cli._v1_open(args, '2026-12-04')
    assert result['status'] == 'ok'
    assert result['email_status'] == 'skipped'


def test_gate_runner_exists_and_is_executable():
    runner = Path(__file__).resolve().parents[1] / 'scripts' / 'redteam_gate.py'
    assert runner.is_file() and runner.stat().st_mode & 0o111

import json
from types import SimpleNamespace
from dataclasses import dataclass

from engine_core import email_board
from engine_core.strategy_engine import adapters, cli
from engine_core.strategy_engine.engine import all_strategy_specs, resolve_strategy_specs
from engine_core.strategy_engine.ledger import SingleAccountLedger
from engine_core.strategy_engine.contracts import Position
from engine_core.strategy_engine.unified_portfolio import (
    B1, C6, DT, UNIFIED_PORTFOLIO_NAME, UnifiedPortfolioConfig, run_unified_intraday)
from engine_core.strategy_engine.mailer import build_auction_preopen_email, RECIPIENT
from test_unified_portfolio import (snap, _recorded_auction_ticks,
    test_drain_sells_overnight_and_settles_then_stops,
    test_preopen_email_switch_matrix, test_preopen_and_v1_skip_td_queries_when_email_false,
    test_preopen_all_off_skips_email_and_c6_off_hides_ice_gate,
    test_unified_mail_copy_adapts_to_pillars_params_and_disabled_state,
    test_unified_only_mail_filters_pillars)


def test_gate1_stale_ticks_raise_retryable():
    tick = _recorded_auction_ticks()[-1]
    with pytest.raises(RuntimeError, match='intraday_0945_ticks_not_ready'):
        adapters._ensure_live_0945_ready('2026-11-16', {tick['symbol']: tick}, {}, {'t4500'})


@pytest.mark.parametrize('unified', [False, True])
def test_gate1_empty_sell_quotes_dict_falls_back_to_0945_without_lockup(unified):
    from engine_core.strategy_engine.engine import StrategyEngine
    tick = _recorded_auction_ticks()[-1]
    symbol = tick['symbol']
    ledger = SingleAccountLedger(initial_cash=10000, cost_bps=0)
    ledger.positions = [Position(symbol, 100, 10, '2026-01-09', '1')]
    snapshot = snap({symbol: tick}, q4500={})
    if unified:
        decision, _ = run_unified_intraday(snapshot, {}, ledger,
            {'position_pillars': {'1': DT}}, UnifiedPortfolioConfig(pillars=(C6, B1, DT)))
    else:
        spec = next(s for s in all_strategy_specs() if s.name == DT)
        decision = StrategyEngine(spec, ledger).run_intraday(snapshot, drain_only=True)
    assert decision['execution']['sell_lockups'] == 0
    assert [t['side'] for t in decision['execution']['trades']] == ['SELL']


@pytest.mark.parametrize('pillar', [DT, 'theme_peer_relay_0925'])
def test_gate1_disable_dt_and_fourth_pillar_sell_overnight_without_lockup(pillar):
    tick = _recorded_auction_ticks()[-1]
    symbol = tick['symbol']
    ledger = SingleAccountLedger(initial_cash=10000, cost_bps=0)
    ledger.positions = [Position(symbol, 100, 10, '2026-01-09', '1')]
    decision, _ = run_unified_intraday(snap({symbol: tick}, q4500=None), {}, ledger,
        {'position_pillars': {'1': pillar}}, UnifiedPortfolioConfig(pillars=(C6, B1)))
    assert decision['execution']['sell_lockups'] == 0
    assert [t['side'] for t in decision['execution']['trades']] == ['SELL']
    assert not ledger.positions


@pytest.mark.parametrize('name,entry', [(DT, {'mode': 'drain'}), (UNIFIED_PORTFOLIO_NAME, {'enabled': 'drain'})])
def test_gate1_drain_two_day_lifecycle_for_standalone_and_unified(tmp_path, monkeypatch, name, entry):
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    original_main = cli.main
    def checked_main(argv):
        if '2026-01-13' in argv:
            monkeypatch.setattr(TDReader, '__init__', lambda *a, **kw: pytest.fail('unexpected T+1 TDReader'))
        return original_main(argv)
    monkeypatch.setattr(cli, 'main', checked_main)
    monkeypatch.setattr(cli, 'send_shadow_email', lambda *a, **kw: pytest.fail('unexpected email'))
    test_drain_sells_overnight_and_settles_then_stops(tmp_path, monkeypatch, name, entry)


def test_gate2_close_recap_never_leaks_email_false_or_midday_disabled_strategies(tmp_path, monkeypatch):
    root = tmp_path / 'shadow_strategies'
    root.mkdir()
    monkeypatch.setenv('CORE_DATA_ROOT', str(tmp_path))
    day = '2026-01-12'
    cfg = {C6: {'enabled': True, 'email': False}, B1: {'enabled': True}}
    path = root / 'strategies.json'
    path.write_text(json.dumps(cfg))
    for name in (C6, B1):
        record = {'strategy': name, 'trade_date': day, 'regime': {}, 'selection': {}}
        (root / f'{name}.jsonl').write_text(json.dumps(record) + '\n')
    cli._write_daily_summary(root, day)
    html = email_board._render_shadow_strategy_section(day)
    assert B1 in html and C6 not in html
    cfg[B1]['email'] = False
    path.write_text(json.dumps(cfg))
    cli._write_daily_summary(root, day)
    assert email_board._render_shadow_strategy_section(day) == ''
    cfg[B1] = {'mode': 'drain'}
    path.write_text(json.dumps(cfg))
    (root / f'{B1}.json').write_text(json.dumps({'last_trade_date': day}))
    record = {'strategy': B1, 'trade_date': day, 'regime': {'label': 'DRAIN_EXIT'}, 'selection': {}}
    (root / f'{B1}.jsonl').write_text(json.dumps(record) + '\n')
    cli._write_daily_summary(root, day)
    assert '清仓退出(DRAIN)' in email_board._render_shadow_strategy_section(day)


def test_gate3_toggle_matrix_and_negative_assertions(tmp_path, monkeypatch):
    for standalone, unified in ((False, False), (False, True), (True, False), (True, True)):
        test_preopen_email_switch_matrix(tmp_path, monkeypatch, standalone, unified)
    test_preopen_and_v1_skip_td_queries_when_email_false(tmp_path, monkeypatch)
    test_preopen_all_off_skips_email_and_c6_off_hides_ice_gate(tmp_path, monkeypatch)
    test_unified_mail_copy_adapts_to_pillars_params_and_disabled_state()
    test_unified_only_mail_filters_pillars(monkeypatch, tmp_path)
    payload = {'unified_only_mail': True, 'unified_preopen': {'enabled': True},
               'v1_enabled': False, 'strategies': [{'name': DT, 'unified_pillar': True,
               'email_enabled': False, 'picks': []}]}
    monkeypatch.setattr(cli, 'load_live_auction_preopen_inputs', lambda *a: payload)
    sent = []
    @dataclass
    class Receipt:
        status: str = 'sent'
    monkeypatch.setattr(cli, 'send_shadow_email', lambda message: sent.append(message) or Receipt())
    args = SimpleNamespace(td_config=None, shadow_dir=tmp_path, stock_static=None,
                           email_to=RECIPIENT, subject_prefix=None)
    assert cli._auction_preopen(args, '2026-01-12')['email_status'] == 'sent'
    for part in sent[0].iter_parts():
        assert '<table' not in part.get_content() and '<pre>' not in part.get_content()


def test_gate4_clean_room_whitelist_blocks_retired_zombies(tmp_path):
    path = tmp_path / 'strategies.json'
    assert {s.name for s in resolve_strategy_specs(path)} == {C6, DT, B1}
    assert len(all_strategy_specs()) == 24
    path.write_text('{}')
    assert resolve_strategy_specs(path) == ()
    path.write_text(json.dumps({C6: {'enabled': True}}))
    assert [s.name for s in resolve_strategy_specs(path)] == [C6]


def test_gate5_guardian_handler_and_daily_stock_static_contract(capsys):
    import guardian_handler
    import static_data_refresh
    assert guardian_handler._gate('always') == 0
    assert json.loads(capsys.readouterr().out)['status'] == 'ready'
    config = {'weekly_days': 7, 'dataset_refresh_days': {'stock_static': 1}}
    assert static_data_refresh._dataset_refresh_days(config, 'stock_static') == 1
    assert static_data_refresh._dataset_refresh_days(config, 'plate_members') == 7


@pytest.mark.parametrize('start,attempts,valid', [
    ('09:46:15', 6, True),
    ('09:45:50', 6, False),
    ('09:46:15', 5, False),
])
def test_gate5_shadow_start_and_retry_guard(monkeypatch, start, attempts, valid):
    from scripts import redteam_gate
    from engine_core.strategy_engine import engine

    events = [
        {'id': 'kaipan_hot_092520', 'timeout': '20s', 'ladder': [{'timeout': '20s'}]},
        {'id': 'limit_up_detail_d1', 'args': {'backfill_depth': 5},
         'ladder': [{'args': {'backfill_depth': 5}}]},
        {'id': 'static_data_refresh_0850', 'trigger': {'start': '08:50:00'},
         'args': {'static_data_refresh': {'dataset_refresh_days': {'stock_static': 1}}},
         'ladder': [{'args': {'static_data_refresh': {'dataset_refresh_days': {'stock_static': 1}}}}]},
        {'id': 'premarket_slice_0850', 'trigger': {'start': '08:51:00'}},
        {'id': 'shadow_strategy_0946', 'trigger': {'start': start}, 'retry': {'max_attempts': attempts}},
    ]
    cfg = {'events': events, 'handlers': {'test': {'cwd': '/'}}}
    registry = {'items': [{'id': 'plate_members', 'fetch_job': {'timeout_seconds': 900}}]}
    monkeypatch.setattr(Path, 'read_text', lambda path, **kwargs: json.dumps(
        registry if path.name == 'datasets.registry.json' else cfg))
    monkeypatch.setattr(Path, 'is_file', lambda path: True)
    monkeypatch.setattr(redteam_gate.subprocess, 'run', lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout='VALID'))
    monkeypatch.setattr(engine, 'load_strategies_config', lambda path: {})
    monkeypatch.setattr(engine, 'resolve_strategy_specs', lambda path: ())
    monkeypatch.setattr(engine, 'resolve_unified_config', lambda *args: None)
    monkeypatch.setattr(engine, 'resolve_router_configs', lambda *args: None)
    monkeypatch.setattr(engine, 'all_strategy_specs', lambda: ())
    monkeypatch.setattr(engine, 'strategy_run_mode', lambda *args: 'off')
    monkeypatch.setattr(engine, 'is_strategy_email_enabled', lambda *args, **kwargs: False)
    if valid:
        redteam_gate.check_live()
    else:
        with pytest.raises(ValueError, match='shadow strategy starts too early or has insufficient retries'):
            redteam_gate.check_live()


def test_gate5_static_refresh_lock_isolation(tmp_path, monkeypatch):
    import guardian_handler
    from engine_core.data_pipeline.ops import FileLock
    monkeypatch.setenv('CORE_DATA_ROOT', str(tmp_path))
    monkeypatch.setenv('GUARDIAN_DRY_RUN', '1')
    calls = []
    monkeypatch.setattr(guardian_handler, '_run_event', lambda request: calls.append(request['event']) or (0, {'status': 'ok'}))
    static = {'event': 'static_data_refresh_0850', 'handler': 'premarket_data'}
    prep = {'event': 'startup_0900', 'handler': 'premarket_data'}
    for name, request, expected in (('premarket-prep.lock', static, 0),
                                    ('static-data-refresh.lock', prep, 0),
                                    ('static-data-refresh.lock', static, 75)):
        lock = FileLock(tmp_path / '.locks' / name)
        lock.acquire()
        try:
            code, payload = guardian_handler._run(request)
        finally:
            lock.release()
        assert code == expected
        if expected:
            assert payload['status'] == 'failed' and payload['retryable'] is True
    assert calls == ['static_data_refresh_0850', 'startup_0900']


def test_gate3_all_off_skips_td_and_mail_at_both_times(tmp_path, monkeypatch):
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    (tmp_path / 'strategies.json').write_text('{}')
    monkeypatch.setattr(TDReader, '__init__', lambda *a, **kw: pytest.fail('unexpected TDReader'))
    monkeypatch.setattr(cli, 'send_shadow_email', lambda *a, **kw: pytest.fail('unexpected email'))
    args = SimpleNamespace(td_config=None, shadow_dir=tmp_path, stock_static=None,
                           email_to=RECIPIENT, subject_prefix=None)
    assert cli._auction_preopen(args, '2026-01-12')['email_status'] == 'skipped'
    assert cli._v1_open(args, '2026-01-12')['email_status'] == 'skipped'


def test_gate3_all_email_false_skips_td_and_mail_at_both_times(tmp_path, monkeypatch):
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    cfg = {name: {'enabled': True, 'email': False} for name in (C6, DT, 'v1_h3_cont_2m')}
    cfg[UNIFIED_PORTFOLIO_NAME] = {'enabled': True, 'email': False}
    (tmp_path / 'strategies.json').write_text(json.dumps(cfg))
    monkeypatch.setattr(TDReader, '__init__', lambda *a, **kw: pytest.fail('unexpected TDReader'))
    monkeypatch.setattr(cli, 'send_shadow_email', lambda *a, **kw: pytest.fail('unexpected email'))
    args = SimpleNamespace(td_config=None, shadow_dir=tmp_path, stock_static=None,
                           email_to=RECIPIENT, subject_prefix=None)
    assert cli._auction_preopen(args, '2026-01-12')['email_status'] == 'skipped'
    assert cli._v1_open(args, '2026-01-12')['email_status'] == 'skipped'
