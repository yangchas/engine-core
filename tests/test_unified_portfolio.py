from engine_core.strategy_engine.contracts import OrderIntent
from engine_core.strategy_engine.ledger import SingleAccountLedger


def test_dust_does_not_create_ghost_buy():
    ledger = SingleAccountLedger()
    ledger.cash = 1e-10
    result = ledger.execute_intraday('2026-01-12', [OrderIntent('BUY', '300001', 1)], {'300001': {'ap1': 10, 'av1': 1}})
    assert result['trades'] == []
    assert ledger.positions == []

from engine_core.strategy_engine.contracts import MarketSnapshot, Position
from engine_core.strategy_engine.unified_portfolio import run_unified_intraday, C6, DT, B1, UNIFIED_PORTFOLIO_NAME
from engine_core.strategy_engine.mailer import build_intraday_shadow_email, build_eod_shadow_email, build_daily_summary_payload, render_daily_summary_md, RECIPIENT
from engine_core.strategy_engine import cli
import pytest


def snap(quotes=None, q30=None, q4500=None):
    return MarketSnapshot('2026-01-12', '2026-01-09', '2026-01-12T09:45:30', {}, [], [], quotes or {}, quotes_093005=q30, quotes_094500=q4500)


def signal(picks, label='AUCTION_ON', exposure=1):
    return {'regime': {'label': label, 'target_exposure': exposure}, 'selection': {'picks': [(x, 0, 10, '') for x in picks]}}


def quote():
    return {'ap1': 10, 'av1': 1, 'bp1': 10, 'bv1': 1}


def test_clock_locked_cash_and_proceeds():
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    ledger.cash = 0
    ledger.positions = [Position('old', 100, 10, '2026-01-09', '1')]
    ledger._batch = 1
    decisions = {C6: signal(['early']), B1: signal(['late'], 'BULL')}
    result, state = run_unified_intraday(snap({'old': quote(), 'late': quote()}, {'early': quote()}), decisions, ledger, {'position_pillars': {'1': C6}})
    assert [(x['side'], x['symbol']) for x in result['execution']['trades']] == [('SELL', 'old'), ('BUY', 'late')]
    assert ledger.cash == pytest.approx(800)
    assert state['position_pillars'] == {'2': B1}


def test_dt_cap_and_consecutive_raw_signal_cooldown():
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    data = {DT: signal(['dt'])}
    result, state = run_unified_intraday(snap(q30={'dt': quote()}), data, ledger, {})
    assert result['execution']['trades'][0]['qty'] == pytest.approx(20)
    assert state['last_dt_signal_date'] == '2026-01-12'
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    result, state = run_unified_intraday(snap(q30={'dt': quote()}), data, ledger, {'last_dt_signal_date': '2026-01-09'})
    assert result['regime']['metrics']['dt_cooled'] is True
    assert not result['execution']['trades']
    assert state['last_dt_signal_date'] == '2026-01-12'


@pytest.mark.parametrize(('label', 'expected'), [('BEAR_GREEN', 500), ('BULL', 1000)])
def test_b1_caps(label, expected):
    symbols = [str(i) for i in range(5)]
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    result, _ = run_unified_intraday(snap({s: quote() for s in symbols}), {B1: signal(symbols, label)}, ledger, {})
    assert sum(t['qty'] * t['price'] for t in result['execution']['trades']) == pytest.approx(expected)
    assert all(t['qty'] * t['price'] <= 200 for t in result['execution']['trades'])


def test_eod_and_mail_chinese_name(tmp_path):
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    decision, _ = run_unified_intraday(snap({'x': quote()}), {B1: signal(['x'], 'BULL')}, ledger, {})
    mark = ledger.mark_eod('2026-01-12', {'x': 11})
    assert mark['equity'] == pytest.approx(1020)
    mark.update(strategy=UNIFIED_PORTFOLIO_NAME, positions=ledger.to_dict()['positions'], stock_names={})
    records = {UNIFIED_PORTFOLIO_NAME: decision}
    marks = {UNIFIED_PORTFOLIO_NAME: mark}
    assert build_daily_summary_payload('2026-01-12', records, marks)['strategies'][0]['nav'] == pytest.approx(1.02)
    assert '三柱统一组合' in render_daily_summary_md('2026-01-12', records, marks)
    assert '统一组合' in str(build_intraday_shadow_email('2026-01-12', records, recipients=[RECIPIENT]))
    assert '统一组合' in str(build_eod_shadow_email('2026-01-12', marks, recipients=[RECIPIENT], intraday_decisions=records))
    assert not cli._unified_portfolio_enabled(tmp_path)


def test_separate_sell_quotes_and_locked_batch():
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    ledger.cash = 0
    ledger.positions = [Position('same', 20, 10, '2026-01-09', '1'), Position('same', 20, 10, '2026-01-09', '2')]
    result, state = run_unified_intraday(snap({'same': quote()}, q4500={}), {}, ledger, {'position_pillars': {'1': DT, '2': C6}})
    assert result['execution']['sell_lockups'] == 1
    assert [(t['side'], t['batch_id']) for t in result['execution']['trades']] == [('SELL', '2')]
    assert state['position_pillars'] == {'1': DT}


def test_same_stock_cap_across_pillars():
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    decisions = {C6: signal(['x']), DT: signal(['x']), B1: signal(['x'], 'BULL')}
    result, _ = run_unified_intraday(snap({'x': quote()}, {'x': quote()}), decisions, ledger, {})
    assert sum(t['qty'] * t['price'] for t in result['execution']['trades']) == pytest.approx(200)


def test_morning_dual_allocation_and_no_replacement():
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    decisions = {C6: signal(['c1', 'c2']), DT: signal(['d'])}
    result, _ = run_unified_intraday(snap(q30={'c1': quote(), 'd': quote()}), decisions, ledger, {})
    spent = {t['symbol']: t['qty'] * t['price'] for t in result['execution']['trades']}
    assert spent == pytest.approx({'c1': 150, 'd': 200})
    assert result['execution']['rejected'] == 1


@pytest.mark.parametrize('pick', ['600001', {'symbol': '600001'}, ('600001', 0, 10, '')])
def test_pick_shapes_and_post_buy_exposure(pick):
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=20)
    decision = {'regime': {'label': 'BULL', 'target_exposure': 1}, 'selection': {'picks': [pick]}}
    result, _ = run_unified_intraday(snap({'600001': quote()}), {B1: decision}, ledger, {})
    held = sum(p.qty * p.cost_basis for p in ledger.positions)
    assert held > 0
    assert result['regime']['target_exposure'] == pytest.approx(held / (ledger.cash + held), abs=1e-12)


def _write_cli_config(root, enabled):
    import json
    config = {spec.name: {'enabled': spec.name in enabled} for spec in cli.all_strategy_specs()}
    config[UNIFIED_PORTFOLIO_NAME] = {'enabled': True}
    (root / 'strategies.json').write_text(json.dumps(config), encoding='utf-8')


def test_cli_unified_shadow_run_and_eod(tmp_path, monkeypatch):
    import gzip
    import json
    from dataclasses import replace
    from pathlib import Path
    from engine_core.sentiment_review.adapters.td_reader import TDReader

    _write_cli_config(tmp_path, {B1, C6, DT})
    fixture = Path(__file__).parent / 'fixtures/real/core_artifacts/c522/daily_kline/2026-10-23/formal/rows.jsonl.gz'
    with gzip.open(fixture, 'rt', encoding='utf-8') as stream:
        rows = [{**row, 'trade_date': row['date']} for row in map(json.loads, stream)]
    monkeypatch.setattr(cli, 'load_live_shadow_snapshot', lambda *args, **kwargs: replace(snap(), trade_date='2026-10-23', prior_trade_date='2026-10-22', asof_ts='2026-10-23T09:45:30'))
    monkeypatch.setattr(TDReader, 'read', lambda self, table, start, end: rows)
    args = ['--trade-date', '2026-10-23', '--td-config', 'unused', '--shadow-dir', str(tmp_path)]
    cli.main(['shadow-run', *args])
    cli.main(['shadow-eod', *args])
    for suffix in ('.json', '.jsonl', '.eod.jsonl'):
        assert (tmp_path / (UNIFIED_PORTFOLIO_NAME + suffix)).is_file()
    summary = json.loads((tmp_path / 'daily_summary/2026-10-23.json').read_text(encoding='utf-8'))
    assert any(row['name'] == UNIFIED_PORTFOLIO_NAME for row in summary['strategies'])


@pytest.mark.parametrize('missing', [B1, C6, DT, 'all'])
def test_cli_unified_missing_pillars_raise(tmp_path, missing):
    enabled = set() if missing == 'all' else {B1, C6, DT} - {missing}
    _write_cli_config(tmp_path, enabled)
    with pytest.raises(ValueError, match='unified portfolio requires pillars'):
        cli.main(['shadow-run', '--trade-date', '2026-10-23', '--td-config', 'unused', '--shadow-dir', str(tmp_path)])
