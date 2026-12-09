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
from engine_core.strategy_engine.mailer import build_auction_preopen_email, build_intraday_shadow_email, build_eod_shadow_email, build_daily_summary_payload, render_daily_summary_md, RECIPIENT
from engine_core.strategy_engine import cli
import pytest


def test_auction_preopen_warms_plate_members_after_send(tmp_path, monkeypatch):
    from dataclasses import dataclass
    from types import SimpleNamespace
    from engine_core.sentiment_review.adapters.td_reader import TDReader

    @dataclass
    class Receipt:
        status: str = 'sent'

    trade_date = '2026-01-12'
    config = tmp_path / 'td_config'
    config.touch()
    args = SimpleNamespace(td_config=config, shadow_dir=tmp_path, stock_static=None,
                           email_to='test@example.com', subject_prefix=None)
    events = []
    monkeypatch.setattr(cli, 'load_live_auction_preopen_inputs', lambda *a: {'total_picks': 0, 'strategies': [{'name': C6, 'picks': []}]})
    monkeypatch.setattr(cli, 'build_auction_preopen_email', lambda *a, **kw: None)
    def send(*args):
        events.append('send')
        return Receipt()
    def warm(self, cutoff, retrospective):
        events.append(('warm', cutoff, retrospective))
        raise RuntimeError('cache unavailable')
    monkeypatch.setattr(cli, 'send_shadow_email', send)
    monkeypatch.setattr(TDReader, 'read_members', warm)
    result = cli._auction_preopen(args, trade_date)
    assert events == ['send', ('warm', f'{trade_date}T09:26:00+08:00', False)]
    assert result['status'] == 'ok'
    assert result['email_status'] == 'sent'


def test_preopen_retired_v1_and_cooldown_banner():
    payload = {'v1_enabled': False, 'unified_preopen': {'enabled': True, 'dt_cooled_today': True}}
    message = build_auction_preopen_email('2026-01-12', payload, recipients=[RECIPIENT])
    for part in message.iter_parts():
        content = part.get_content()
        assert '09:32' not in content
        assert '统一组合仓控' in content
        assert 'dt_s3 连日冷却' in content


def test_v1_disabled_never_sends(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(cli, 'load_live_v1_open_inputs', lambda *args: {'v1_enabled': False, 'total_picks': 0})
    def fail_send(*args):
        pytest.fail('disabled V1 must not send mail')
    monkeypatch.setattr(cli, 'send_shadow_email', fail_send)
    args = SimpleNamespace(td_config=None, shadow_dir=None, stock_static=None, email_to='test@example.com', subject_prefix=None)
    result = cli._v1_open(args, '2026-01-12')
    assert result['detail'] == 'v1_open disabled (v1_h3_cont_2m retired)'
    assert result['email_status'] == 'skipped'


def test_unified_evidence_and_mail_rendering():
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    c6 = signal(['early'])
    c6['selection']['evidence'] = [{'symbol': 'early', 'ret_45': 2.5, 'amt25_yuan': 100000}]
    decisions = {C6: c6, DT: signal(['dt']), B1: signal(['late'], 'BULL')}
    result, _ = run_unified_intraday(snap({'late': quote()}, {'early': quote(), 'dt': quote()}), decisions, ledger, {'last_dt_signal_date': '2026-01-09'})
    metrics = result['regime']['metrics']
    assert metrics == {'dt_cooled': True, 'active_pillars': [C6, B1], 'morning_cap': .5, 'single_stock_cap': .2, 'b1_bear_green_cap': .5}
    assert result['selection']['themes'] == ['冰点', '双模绿灯']
    first = result['selection']['evidence'][0]
    assert {k: first[k] for k in ('symbol', 'origin', 'origin_short', 'price', 'amount_yuan', 'weight_pct', 'ret_45', 'amt25_yuan')} == {'symbol': 'early', 'origin': C6, 'origin_short': '冰点', 'price': 10, 'amount_yuan': 200, 'weight_pct': 20, 'ret_45': 2.5, 'amt25_yuan': 100000}
    records = {UNIFIED_PORTFOLIO_NAME: result}
    mark = ledger.mark_eod('2026-01-12', {'early': 10, 'late': 10})
    mark.update(strategy=UNIFIED_PORTFOLIO_NAME, positions=ledger.to_dict()['positions'], stock_names={})
    marks = {UNIFIED_PORTFOLIO_NAME: mark}
    summary = build_daily_summary_payload('2026-01-12', records, marks)['strategies'][0]['derivation']
    assert '冰点/双模绿灯' in summary and 'dt连日冷却跳过' in summary and '板块未知' not in summary
    for message in (build_intraday_shadow_email('2026-01-12', records, recipients=[RECIPIENT]), build_eod_shadow_email('2026-01-12', marks, recipients=[RECIPIENT], intraday_decisions=records)):
        for part in message.iter_parts():
            content = part.get_content()
            assert '涨幅 未知' not in content and '竞价额 未知' not in content and '板块未知' not in content
            assert 'dt连日冷却跳过' in content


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
    assert '统一1只' in str(build_intraday_shadow_email('2026-01-12', records, recipients=[RECIPIENT])['Subject'])
    assert '统一组合' in str(build_eod_shadow_email('2026-01-12', marks, recipients=[RECIPIENT], intraday_decisions=records))
    assert not cli._unified_portfolio_enabled(tmp_path)


def test_separate_sell_quotes_and_locked_batch():
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    ledger.cash = 0
    ledger.positions = [Position('same', 20, 10, '2026-01-09', '1'), Position('same', 20, 10, '2026-01-09', '2')]
    tick = _recorded_auction_ticks()[-1]
    result, state = run_unified_intraday(snap({'same': quote()}, q4500={tick['symbol']: tick}), {}, ledger, {'position_pillars': {'1': DT, '2': C6}})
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


def test_cli_unified_dynamic_pillars_and_all_off_skip(tmp_path, monkeypatch):
    from dataclasses import replace
    _write_cli_config(tmp_path, {B1, C6})
    monkeypatch.setattr(cli, 'load_live_shadow_snapshot', lambda *a, **kw: replace(snap(), trade_date='2026-10-23', prior_trade_date='2026-10-22', asof_ts='2026-10-23T09:45:30'))
    args = ['shadow-run', '--trade-date', '2026-10-23', '--td-config', 'unused', '--shadow-dir', str(tmp_path)]
    cli.main(args)
    assert (tmp_path / (UNIFIED_PORTFOLIO_NAME + '.jsonl')).exists()
    _write_cli_config(tmp_path, set())
    monkeypatch.setattr(cli, 'load_live_shadow_snapshot', lambda *a, **kw: pytest.fail('unexpected TD query'))
    assert cli.main(args) is None
    import json
    assert json.loads((tmp_path / 'daily_summary/2026-10-23.json').read_text())['strategies'] == []


def test_preopen_cooldown_pick_is_visually_skipped():
    payload = {'v1_enabled': False, 'total_picks': 1,
               'unified_preopen': {'enabled': True, 'dt_cooled_today': True},
               'strategies': [{'name': DT, 'status': 'buy', 'picks': [{'symbol': '300001'}]}]}
    html = build_auction_preopen_email('2026-01-12', payload, recipients=[RECIPIENT]).get_body(preferencelist=('html',)).get_content()
    assert '冷却跳过' in html and '1px dashed #CBD5E1' in html
    assert '<table' not in html
    assert 'padding:14px 14px 12px' in html
    assert 'padding:9px 12px 5px;display:flex' in html
    assert 'background:#F1F5F9;border-top:1px solid #E2E8F0' in html
    assert 'background:#FFFBEB;color:#B45309;border:1px solid #FDE68A' in html
    assert '<span style="color:#92400E;background:#FFFBEB">冷却跳过</span>' not in html
    assert '<pre>' not in html


def test_dispatch_unified_hierarchy_and_eod_priority():
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    decision, _ = run_unified_intraday(snap({'x': quote()}, {'x': quote()}), {C6: signal(['x'])}, ledger, {})
    import copy
    pillar = copy.deepcopy(decision)
    pillar['strategy'] = DT
    pillar['regime']['label'] = 'AUCTION_ON'
    pillar['selection']['themes'] = []
    pillar['selection']['picks'] = []
    pillar['selection']['evidence'] = []
    records = {DT: pillar, UNIFIED_PORTFOLIO_NAME: decision}
    html = build_intraday_shadow_email('2026-01-12', records, recipients=[RECIPIENT]).get_body(preferencelist=('html',)).get_content()
    assert html.index('统一组合实盘指令') < html.index('子柱原始信号对照')
    assert '<table' not in html and '<pre>' not in html
    mark = ledger.mark_eod('2026-01-12', {'x': 11})
    mark.update(strategy=UNIFIED_PORTFOLIO_NAME, positions=ledger.to_dict()['positions'], stock_names={})
    marks = {DT: dict(mark, strategy=DT), UNIFIED_PORTFOLIO_NAME: mark}
    summary = build_daily_summary_payload('2026-01-12', records, marks)
    assert '竞价候选(0股)' in summary['strategies'][0]['derivation']
    message = build_eod_shadow_email('2026-01-12', marks, recipients=[RECIPIENT], intraday_decisions=records)
    assert '统一组合净值' in str(message['Subject'])
    html = message.get_body(preferencelist=('html',)).get_content()
    assert html.index('统一组合') < html.index('龙虎榜')
    assert '<table' not in html and '<pre>' not in html
    assert 'background:#EFF6FF;padding:10px 12px;display:flex' in html
    assert 'flex:1 1 28%' in html
    assert all(label in html for label in ('最大回撤 MDD%', '可用现金', '持仓市值'))


def test_live_names_replays_recorded_td_and_fallback(monkeypatch):
    import json
    from pathlib import Path
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    from engine_core.strategy_engine.adapters import _live_names

    fixture = Path(__file__).parent / 'fixtures/real/td_stock_static_2026-11-16_001381_1341.json'
    recorded = json.loads(fixture.read_text(encoding='utf-8'))
    row = json.loads(recorded['rows'][0][recorded['columns'].index('payload')])
    local = next((Path(__file__).parent / 'fixtures/real/core_artifacts/c651/stock_static').rglob('rows.jsonl.gz'))
    reader = TDReader()
    monkeypatch.setattr(reader, 'read_stock_static', lambda *args: {'rows': [row]})
    names, source = _live_names(reader, '2026-11-16T09:25:00+08:00', local)
    assert names['001381'] == '皇冠新材'
    assert source == 'td_stock_static_as_of'

    # Inject an inconsistent ST flag into a recorded row to exercise the guard.
    row['is_st'] = True
    names, source = _live_names(reader, '2026-11-16T09:25:00+08:00', local)
    assert names['001381'] == 'ST皇冠新材'
    row['is_st'] = False

    def latest_only(asof, retrospective):
        return {'rows': [row]} if retrospective else None
    monkeypatch.setattr(reader, 'read_stock_static', latest_only)
    names, source = _live_names(reader, '2026-11-16T09:25:00+08:00', local)
    assert names['001381'] == '皇冠新材'
    assert source == 'td_stock_static_latest'

    from engine_core.strategy_engine.adapters import _read_names
    expected = {k: v for k, v in _read_names(local).items() if v}
    monkeypatch.setattr(reader, 'read_stock_static', lambda *args: None)
    assert _live_names(reader, '2026-11-16T09:25:00+08:00', local) == (expected, 'static_fallback_may_be_retrospective')
    def unavailable(*args):
        raise ConnectionError('injected TD failure')
    monkeypatch.setattr(reader, 'read_stock_static', unavailable)
    assert _live_names(reader, '2026-11-16T09:25:00+08:00', local) == (expected, 'static_fallback_may_be_retrospective')


def _recorded_auction_ticks():
    import json
    from pathlib import Path
    path = Path(__file__).parent / 'fixtures/real/td_stock_tick_2026-11-16_002425_092430_092600_1344.json'
    captured = json.loads(path.read_text(encoding='utf-8'))
    return [dict(zip(captured['columns'], row)) for row in captured['rows']]


def test_resolve_strategy_specs_uses_strict_whitelist_when_config_exists(tmp_path):
    import json
    from engine_core.strategy_engine.engine import all_strategy_specs, resolve_strategy_specs
    path = tmp_path / 'strategies.json'
    path.write_text(json.dumps({C6: {'enabled': True}}), encoding='utf-8')
    assert [spec.name for spec in resolve_strategy_specs(path)] == [C6]
    assert {spec.name for spec in all_strategy_specs() if spec.enabled} == {B1, C6, DT}


def test_unified_portfolio_accepts_fourth_registered_pillar_via_config(tmp_path):
    import json
    from engine_core.strategy_engine.engine import load_strategies_config, resolve_strategy_specs, resolve_unified_config, spec_by_name
    fourth = 'theme_peer_relay_0925'
    path = tmp_path / 'strategies.json'
    path.write_text(json.dumps({fourth: {'enabled': True}, UNIFIED_PORTFOLIO_NAME: {
        'enabled': True, 'pillars': [C6, DT, B1, fourth, 'invalid']}}), encoding='utf-8')
    enabled_names = {spec.name for spec in resolve_strategy_specs(path)}
    enabled, config, active = resolve_unified_config(load_strategies_config(path), enabled_names)
    assert enabled and active == config.pillars == (fourth,)
    tick = _recorded_auction_ticks()[-1]
    symbol = tick['symbol']
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    result, state = run_unified_intraday(snap(q30={symbol: tick}), {fourth: signal([symbol])}, ledger, {}, config)
    assert result['execution']['trades'][0]['price'] == tick['ap1_milli'] / 1000
    assert result['selection']['evidence'][0]['origin_short'] == spec_by_name()[fourth].short_name
    assert result['selection']['themes'] == [spec_by_name()[fourth].short_name]
    assert ledger.positions[0].qty * ledger.positions[0].cost_basis == pytest.approx(200)
    assert list(state['position_pillars'].values()) == [fourth]


def test_prematch_auction_tick_from_recorded_td():
    from engine_core.sentiment_review.adapters.td_reader import _fill_prematch_auction_tick

    prematch, final = _recorded_auction_ticks()[-2:]
    # Fault injection on real rows exercises zero-amount final and unmatched book guards.
    final['amt_yuan'] = 0
    original = final.copy()
    assert _fill_prematch_auction_tick(final) == original
    assert _fill_prematch_auction_tick(prematch)['amt_yuan'] == 132898032
    assert prematch['vol_units'] == 304812
    unmatched = _recorded_auction_ticks()[-2]
    unmatched['ap1_milli'] += 10
    assert _fill_prematch_auction_tick(unmatched)['amt_yuan'] == 0
    missing_price = _recorded_auction_ticks()[-2]
    missing_price['px_milli'] = None
    assert _fill_prematch_auction_tick(missing_price)['px_milli'] == 4360
    assert missing_price['amt_yuan'] == 132898032


def test_td_reader_auction_query_windows(monkeypatch):
    import sys
    from types import SimpleNamespace
    from engine_core.sentiment_review.adapters.td_reader import TDReader

    captured = _recorded_auction_ticks()
    class Cursor:
        def __init__(self, empty):
            self.empty = empty
            self.queries = []
            self.description = [(name,) for name in captured[0]]
        def execute(self, sql):
            self.queries.append(sql)
        def fetchall(self):
            return [] if self.empty else [tuple(captured[-2].values())]
        def close(self):
            pass
    class Connection:
        def __init__(self, cursor):
            self.cur = cursor
        def cursor(self):
            return self.cur
        def close(self):
            pass
    cursor = Cursor(False)
    monkeypatch.setitem(sys.modules, 'taos', SimpleNamespace(connect=lambda **kw: Connection(cursor)))
    reader = TDReader()
    rows = reader.read_ticks('2026-11-16', '09:25:05')
    assert "ts >= '2026-11-16 09:24:30'" in cursor.queries[0]
    assert rows[0]['amt_yuan'] == 132898032
    cursor.queries.clear()
    reader.read_ticks('2026-11-16', '09:20:00')
    assert "ts >= '2026-11-16 09:20:00'" in cursor.queries[0]
    cursor.empty = True
    cursor.queries.clear()
    reader.read_ticks('2026-11-16', '09:25:05')
    assert 'kaipanla_fenbi2' in cursor.queries[1]
    assert "ts >= '2026-11-16 09:25:00'" in cursor.queries[1]


def test_members_redis_cache_version_integrity_and_failure(monkeypatch):
    import gzip
    import json
    import sys
    from pathlib import Path
    from unittest.mock import MagicMock
    from engine_core.sentiment_review.adapters import td_reader
    from engine_core.data_pipeline import reference_snapshot_td

    fixture = Path(__file__).parent / 'fixtures/real/core_artifacts/c594/plate_members/2026-10-28/current/rows.jsonl.gz'
    with gzip.open(fixture, 'rt', encoding='utf-8') as stream:
        rows = [json.loads(next(stream))]
    result = {'version': 'v1', 'sha256': 'digest1', 'row_count': len(rows), 'rows': rows}
    marker = [tuple(result[k] for k in ('version', 'row_count', 'sha256'))]
    store = MagicMock()
    store.__enter__.return_value = store
    store.read_as_of.side_effect = lambda *args: dict(result)
    monkeypatch.setitem(sys.modules, 'taos', MagicMock())
    monkeypatch.setattr(reference_snapshot_td, 'ReferenceSnapshotStore', lambda **kwargs: store)
    monkeypatch.setattr(td_reader, '_resolve_members_marker', lambda *args: marker[0])
    client = MagicMock()
    values = {}
    client.get.side_effect = values.get
    client.set.side_effect = lambda key, value, ex: values.update({key: value})
    monkeypatch.setattr(td_reader, '_redis_cache_client', lambda: client)
    reader = td_reader.TDReader()
    assert reader.read_members('2026-10-29T09:25:00+08:00', False) == result
    client.set.assert_called_once()
    assert client.set.call_args.kwargs['ex'] == 86400
    assert client.set.call_args.args[0] == 'core:cache:data:plate_members:v1'
    assert reader.read_members('2026-10-29T09:25:00+08:00', False) == result
    assert store.read_as_of.call_count == 1
    result.update(version='v2', sha256='digest2')
    marker[0] = ('v2', len(rows), 'digest2')
    assert reader.read_members('2026-10-29T09:25:00+08:00', False) == result
    assert store.read_as_of.call_count == 2
    broken = dict(result, sha256='corrupt')
    values['core:cache:data:plate_members:v2'] = gzip.compress(json.dumps(broken).encode())
    assert reader.read_members('2026-10-29T09:25:00+08:00', False) == result
    assert store.read_as_of.call_count == 3
    client.get.side_effect = ConnectionError('injected')
    client.set.side_effect = ConnectionError('injected')
    assert reader.read_members('2026-10-29T09:25:00+08:00', False) == result
    assert store.read_as_of.call_count == 4


def test_members_marker_selection_matches_snapshot_store(monkeypatch):
    import json
    from pathlib import Path
    from unittest.mock import MagicMock
    from engine_core.sentiment_review.adapters.td_reader import _resolve_members_marker

    recorded = json.loads((Path(__file__).parent / 'fixtures/real/td/outputs/reference_snapshot_plate_members_latest.json').read_text())['value']
    marker = (recorded['version'], recorded['row_count'], recorded['sha256'], recorded['available_at'])
    store = MagicMock(database='core_data')
    store._run.return_value = marker
    assert _resolve_members_marker(store, None, True) == marker[:3]
    assert 'ORDER BY ts DESC LIMIT 1' in store._run.call_args.args[0]
    store._run.return_value = [marker]
    assert _resolve_members_marker(store, recorded['available_at'], False) == marker[:3]
    assert _resolve_members_marker(store, '2020-01-01T00:00:00+00:00', False) is None
    assert _resolve_members_marker(store, '2026-01-01T00:00:00', False) is None


def test_live_shadow_three_pillars_skip_retired_queries(tmp_path, monkeypatch):
    import gzip
    import json
    from pathlib import Path
    from unittest.mock import MagicMock
    from engine_core.sentiment_review.adapters import td_reader
    from engine_core.strategy_engine import adapters

    _write_cli_config(tmp_path, {B1, C6, DT})
    fixture = Path(__file__).parent / 'fixtures/real/core_artifacts/c522/daily_kline/2026-10-23/formal/rows.jsonl.gz'
    with gzip.open(fixture, 'rt', encoding='utf-8') as stream:
        daily = [json.loads(line) for line in stream]
    ticks = _recorded_auction_ticks()
    day, prev = '2026-11-17', '2026-10-23'
    calls = []
    reader = MagicMock()
    reader.read_members.return_value = {'rows': []}
    monkeypatch.setattr(td_reader, 'TDReader', lambda **kwargs: reader)
    monkeypatch.setattr(adapters, '_bars', lambda *args: {prev: {str(row['symbol']): row for row in daily}})
    monkeypatch.setattr(adapters, '_live_names', lambda *args: ({}, 'fixture'))
    def read_ticks(reader, date, cutoff):
        calls.append((date, cutoff))
        return {str(row['symbol']): {k: v for k, v in row.items() if k != 'ts'} for row in ticks}
    def read_after(reader, date, cutoff, lower):
        calls.append((date, cutoff))
        return {str(row['symbol']): row for row in ticks}
    monkeypatch.setattr(adapters, '_ticks', read_ticks)
    monkeypatch.setattr(adapters, '_ticks_after', read_after)
    snapshot = adapters.load_live_shadow_snapshot(day, 'cfg', shadow_dir=tmp_path)
    assert snapshot.source_metadata['resonance_source'] == 'disabled'
    assert not any(c.args and c.args[0] == 'limit_up_detail' for c in reader.read.call_args_list)
    assert all((day, cutoff) not in calls for cutoff in ('09:31:30', '09:32:00', '09:32:05'))
    assert (prev, adapters.AUCTION_TICK_CUTOFF) not in calls


def test_declarative_strategy_config():
    from engine_core.strategy_engine.engine import (all_strategy_specs, spec_by_name,
        is_strategy_email_enabled, resolve_unified_config)
    specs = all_strategy_specs()
    assert set(spec_by_name()) == {s.name for s in specs}
    assert all(s.display_name and s.short_name and s.mail_slots for s in specs)
    assert {s.name for s in specs if s.uses_ice_gate} == {C6, 'c6_ice_low_vol_45', 'r2_b1_ice25_s6'}
    assert {s.name for s in specs if s.strict_buy_quotes} == {'c6_ice_low_vol_45', 'solo_vol3x_lift35', 'tld_auction_lift', 'lkl_space_dragon', 'lkl_first_break_rebound', 'cyb_20cm_space_1b'}
    assert {s.name for s in specs if s.strict_execution_fallback} == {'solo_vol3x_lift35', 'tld_auction_lift', 'lkl_space_dragon', 'lkl_first_break_rebound', 'cyb_20cm_space_1b'}
    assert spec_by_name()[DT].data_needs >= {'auction', 't3005', 't4500'}
    assert spec_by_name()[DT].mail_slots == ('0926', '0946', '1810')
    assert not is_strategy_email_enabled(C6, {C6: {'enabled': False, 'email': True}})
    assert not is_strategy_email_enabled(C6, {C6: {'enabled': True, 'email': False}})
    assert is_strategy_email_enabled(C6, {C6: True})
    cfg = {UNIFIED_PORTFOLIO_NAME: {'enabled': True, 'pillars': [C6, DT, B1],
           'params': {'single_stock_cap': .25, 'dt_cooldown': False}}}
    enabled, config, active = resolve_unified_config(cfg, {C6, B1})
    assert enabled and active == config.pillars == (C6, B1)
    assert config.single_stock_cap == .25 and config.dt_cooldown is False
    assert resolve_unified_config(cfg, set())[2] == ()


@pytest.mark.parametrize('pillars', [(C6,), (C6, B1)])
def test_dynamic_pillars_with_recorded_quote(pillars):
    from engine_core.strategy_engine.unified_portfolio import UnifiedPortfolioConfig
    tick = _recorded_auction_ticks()[-1]
    symbol = tick['symbol']
    quotes = {symbol: tick}
    ledger = SingleAccountLedger(initial_cash=10000, cost_bps=0)
    decisions = {C6: signal([symbol]), DT: signal([symbol])}
    result, state = run_unified_intraday(snap(quotes, quotes), decisions, ledger,
        {'last_dt_signal_date': '2026-01-09'}, UnifiedPortfolioConfig(pillars=pillars, single_stock_cap=.25))
    assert result['regime']['metrics']['dt_cooled'] is False
    assert result['regime']['metrics']['active_pillars'] == [C6]
    assert state['last_dt_signal_date'] == '2026-01-09'
    assert result['execution']['trades'][0]['qty'] * result['execution']['trades'][0]['price'] == pytest.approx(2500)


def test_unified_config_validation_and_loading(tmp_path):
    from engine_core.strategy_engine.engine import load_strategies_config, resolve_unified_config
    path = tmp_path / 'strategies.json'
    assert load_strategies_config(path) == {}
    path.write_text('[]')
    with pytest.raises(ValueError):
        load_strategies_config(path)
    for params in ({'single_stock_cap': 1.1}, {'cost_bps': 20000}, {'dt_cooldown': 1}, {'morning_cap': float('nan')}):
        with pytest.raises(ValueError):
            resolve_unified_config({UNIFIED_PORTFOLIO_NAME: {'params': params}})
    enabled, config, active = resolve_unified_config({UNIFIED_PORTFOLIO_NAME: {'enabled': True, 'pillars': [B1, 'invalid', C6]}})
    assert enabled and config.pillars == active == (B1, C6)


def test_preopen_all_off_skips_email_and_c6_off_hides_ice_gate(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from engine_core.strategy_engine.mailer import build_auction_preopen_email, RECIPIENT
    _write_cli_config(tmp_path, set())
    monkeypatch.setattr(cli, 'load_live_auction_preopen_inputs', lambda *a: {'strategies': [], 'total_picks': 0})
    monkeypatch.setattr(cli, 'send_shadow_email', lambda *a: pytest.fail('unexpected email'))
    args = SimpleNamespace(td_config=None, shadow_dir=tmp_path, stock_static=None, email_to=RECIPIENT, subject_prefix=None)
    assert cli._auction_preopen(args, '2026-10-23')['email_status'] == 'skipped'
    msg = build_auction_preopen_email('2026-10-23', {'strategies': [{'name': DT, 'picks': []}], 'show_ice_gate': False, 'v1_enabled': False}, recipients=[RECIPIENT])
    body = msg.get_body(preferencelist=('html',)).get_content() + msg.get_body(preferencelist=('plain',)).get_content()
    assert '冰点门控' not in body
    assert '冰点20cm大跌抄底' not in body
    import json
    from dataclasses import replace
    from engine_core.strategy_engine.mailer import build_intraday_shadow_email
    _write_cli_config(tmp_path, {C6})
    monkeypatch.setattr(cli, 'load_live_shadow_snapshot', lambda *a, **kw: replace(snap(), trade_date='2026-10-23', prior_trade_date='2026-10-22', asof_ts='2026-10-23T09:45:30'))
    cli.main(['shadow-run', '--trade-date', '2026-10-23', '--td-config', 'unused', '--shadow-dir', str(tmp_path)])
    record = json.loads((tmp_path / (C6 + '.jsonl')).read_text())
    msg = build_intraday_shadow_email('2026-10-23', {C6: record}, recipients=[RECIPIENT])
    body = msg.get_body(preferencelist=('html',)).get_content() + msg.get_body(preferencelist=('plain',)).get_content()
    assert all(term not in body for term in ('板块池', '大盘与板块', '候选观察'))


def test_email_flag_false_hides_strategy_from_mail_while_running_ledger(tmp_path, monkeypatch):
    import json
    from dataclasses import replace
    _write_cli_config(tmp_path, {B1})
    path = tmp_path / 'strategies.json'
    cfg = json.loads(path.read_text())
    cfg[B1]['email'] = False
    path.write_text(json.dumps(cfg))
    monkeypatch.setattr(cli, 'load_live_shadow_snapshot', lambda *a, **kw: replace(snap(), trade_date='2026-10-23', prior_trade_date='2026-10-22', asof_ts='2026-10-23T09:45:30'))
    cli.main(['shadow-run', '--trade-date', '2026-10-23', '--td-config', 'unused', '--shadow-dir', str(tmp_path)])
    assert (tmp_path / (B1 + '.jsonl')).exists()
    assert cli._email_shadow_names(tmp_path) == [UNIFIED_PORTFOLIO_NAME]
    cfg[UNIFIED_PORTFOLIO_NAME]['email'] = False
    path.write_text(json.dumps(cfg))
    assert cli._email_shadow_names(tmp_path) == []


@pytest.mark.parametrize('q4500', [None, {}])
def test_unified_disabling_dt_sells_overnight_dt_without_lockup(q4500):
    from engine_core.strategy_engine.unified_portfolio import UnifiedPortfolioConfig
    ledger = SingleAccountLedger(initial_cash=1000, cost_bps=0)
    ledger.cash = 0
    ledger.positions = [Position('old', 100, 10, '2026-01-09', '1')]
    result, _ = run_unified_intraday(snap({'old': quote()}, q4500=q4500), {}, ledger,
                                     {'position_pillars': {'1': DT}}, UnifiedPortfolioConfig(pillars=(C6, B1)))
    assert result['execution']['sell_lockups'] == 0
    assert [t['side'] for t in result['execution']['trades']] == ['SELL']


def test_daily_summary_excludes_email_false_and_clears_stale_file(tmp_path):
    import json
    _write_cli_config(tmp_path, {C6, B1})
    path = tmp_path / 'strategies.json'
    cfg = json.loads(path.read_text())
    cfg[C6]['email'] = False
    cfg[UNIFIED_PORTFOLIO_NAME]['email'] = False
    path.write_text(json.dumps(cfg))
    for name in (C6, B1):
        record = {'strategy': name, 'trade_date': '2026-01-12', 'regime': {}, 'selection': {}}
        (tmp_path / (name + '.jsonl')).write_text(json.dumps(record) + '\n')
    summary_path = tmp_path / 'daily_summary/2026-01-12.json'
    cli._write_daily_summary(tmp_path, '2026-01-12')
    assert [s['name'] for s in json.loads(summary_path.read_text())['strategies']] == [B1]
    cfg[B1]['email'] = False
    path.write_text(json.dumps(cfg))
    cli._write_daily_summary(tmp_path, '2026-01-12')
    assert json.loads(summary_path.read_text())['strategies'] == []
    assert C6 not in (summary_path.with_suffix('.md')).read_text()


def test_preopen_and_v1_skip_td_queries_when_email_false(tmp_path, monkeypatch):
    import json
    from engine_core.sentiment_review.adapters.td_reader import TDReader
    from engine_core.strategy_engine.adapters import load_live_auction_preopen_inputs, load_live_v1_open_inputs
    v1 = 'v1_h3_cont_2m'
    _write_cli_config(tmp_path, {C6, v1})
    path = tmp_path / 'strategies.json'
    cfg = json.loads(path.read_text())
    for name in (C6, v1, UNIFIED_PORTFOLIO_NAME):
        cfg[name]['email'] = False
    path.write_text(json.dumps(cfg))
    monkeypatch.setattr(TDReader, '__init__', lambda *a, **kw: pytest.fail('unexpected TDReader'))
    preopen = load_live_auction_preopen_inputs('2026-01-12', None, tmp_path)
    opening = load_live_v1_open_inputs('2026-01-12', None, tmp_path)
    assert preopen['active_strategy_count'] >= 1 and preopen['email_strategy_count'] == 0
    assert preopen['strategies'] == [] and preopen['total_picks'] == 0
    assert opening['enabled'] and opening['v1_enabled'] and not opening['email_enabled']
    assert opening['picks'] == [] and opening['total_picks'] == 0
    assert 'artifact' in preopen and 'artifact' in opening
    assert set(preopen).issuperset({'symbol_names', 'newly_monitored_symbols', 'sev_pos_trigger_symbols'})
    assert set(opening).issuperset({'symbol_names', 'newly_monitored_symbols', 'sev_pos_trigger_symbols'})


def test_unified_mail_copy_adapts_to_pillars_params_and_disabled_state():
    payload = {'v1_enabled': False, 'unified_preopen': {'enabled': True, 'active_pillars': [C6], 'morning_cap': .3}}
    message = build_auction_preopen_email('2026-01-12', payload, recipients=[RECIPIENT])
    for part in message.iter_parts():
        assert '早盘≤30%' in part.get_content() and '熊市绿灯' not in part.get_content()
    payload['unified_preopen']['enabled'] = False
    for part in build_auction_preopen_email('2026-01-12', payload, recipients=[RECIPIENT]).iter_parts():
        assert '竞价预判模式' in part.get_content() and 'V1 已停发' not in part.get_content()
    record = {'regime': {'label': 'UNIFIED_ACTIVE', 'metrics': {'morning_cap': .3}}, 'selection': {}}
    result = build_daily_summary_payload('2026-01-12', {UNIFIED_PORTFOLIO_NAME: record})
    assert '早盘≤30%' in result['strategies'][0]['derivation']


def test_drain_mode_configuration_contract():
    from engine_core.strategy_engine.engine import strategy_run_mode, is_strategy_enabled, is_strategy_email_enabled
    for value in ('drain', {'mode': ' DRAIN '}, {'enabled': 'drain'}):
        cfg = {DT: value}
        assert strategy_run_mode(DT, cfg) == 'drain'
        assert not is_strategy_enabled(DT, cfg)
        assert not is_strategy_email_enabled(DT, cfg)
        assert is_strategy_email_enabled(DT, cfg, allow_drain=True)


@pytest.mark.parametrize('name,entry', [(DT, {'mode': 'drain'}), (UNIFIED_PORTFOLIO_NAME, {'enabled': 'drain'})])
def test_drain_sells_overnight_and_settles_then_stops(tmp_path, monkeypatch, name, entry):
    import json
    from dataclasses import replace
    from engine_core.sentiment_review.adapters.td_reader import TDReader

    tick = _recorded_auction_ticks()[-1]
    symbol = tick['symbol']
    ledger = SingleAccountLedger(initial_cash=10000, cost_bps=0)
    ledger.cash = 9000
    ledger.positions = [Position(symbol, 100, 10, '2026-01-09', '1')]
    config = {name: entry}
    (tmp_path / 'strategies.json').write_text(json.dumps(config))
    saved = {'last_trade_date': '2026-01-09', 'ledger': ledger.to_dict(), 'portfolio_state': {'position_pillars': {'1': DT}, 'last_dt_signal_date': '2026-01-09'}}
    (tmp_path / (name + '.json')).write_text(json.dumps(saved))
    quotes = {symbol: tick}
    snapshot = snap(quotes, quotes, quotes)
    calls = []
    monkeypatch.setattr(cli, 'load_live_shadow_snapshot', lambda *a, **k: calls.append('snapshot') or snapshot)
    monkeypatch.setattr(TDReader, 'read', lambda *a: [])
    monkeypatch.setattr(cli, 'update_macro_regime_history', lambda *a, **k: None)
    args = ['--trade-date', '2026-01-12', '--td-config', 'unused', '--shadow-dir', str(tmp_path)]
    cli.main(['shadow-run', *args])
    decision = json.loads((tmp_path / (name + '.jsonl')).read_text())
    assert [t['side'] for t in decision['execution']['trades']] == ['SELL']
    assert all(i['side'] == 'SELL' for i in decision['intents'])
    if name == UNIFIED_PORTFOLIO_NAME:
        assert json.loads((tmp_path / (name + '.json')).read_text())['portfolio_state']['last_dt_signal_date'] == '2026-01-09'
    cli.main(['shadow-eod', *args])
    assert json.loads((tmp_path / (name + '.eod.jsonl')).read_text())['nav'] > 0
    summary = json.loads((tmp_path / 'daily_summary/2026-01-12.json').read_text())
    assert '清仓退出' in summary['strategies'][0]['derivation']
    calls.clear()
    later = ['--trade-date', '2026-01-13', '--td-config', 'unused', '--shadow-dir', str(tmp_path)]
    assert cli.main(['shadow-run', *later]) is None
    assert cli.main(['shadow-eod', *later]) is None
    assert not calls
    assert not (tmp_path / 'daily_summary/2026-01-13.json').exists()


def test_unified_drain_does_not_buy_on_signals():
    tick = _recorded_auction_ticks()[-1]
    symbol = tick['symbol']
    ledger = SingleAccountLedger(initial_cash=10000, cost_bps=0)
    ledger.positions = [Position(symbol, 100, 10, '2026-01-09', '1')]
    quotes = {symbol: tick}
    decision, state = run_unified_intraday(snap(quotes, quotes, quotes), {DT: signal([symbol]), C6: signal([symbol])}, ledger,
        {'position_pillars': {'1': DT}, 'last_dt_signal_date': '2026-01-09'}, drain_only=True)
    assert [t['side'] for t in decision['execution']['trades']] == ['SELL']
    assert decision['regime']['metrics']['active_pillars'] == []
    assert not decision['regime']['metrics']['dt_cooled']
    assert state['last_dt_signal_date'] == '2026-01-09'


def test_unified_only_mail_filters_pillars(monkeypatch, tmp_path):
    from dataclasses import dataclass
    from types import SimpleNamespace
    tick = _recorded_auction_ticks()[-1]
    payload = {'unified_only_mail': True, 'unified_preopen': {'enabled': True}, 'v1_enabled': False,
               'strategies': [{'name': DT, 'unified_pillar': True, 'email_enabled': False, 'status': 'buy', 'picks': [{'symbol': tick['symbol']}]},
                              {'name': B1, 'unified_pillar': False, 'email_enabled': False, 'picks': []}]}
    monkeypatch.setattr(cli, 'load_live_auction_preopen_inputs', lambda *a: payload)
    sent = []
    @dataclass
    class Receipt:
        status: str = 'sent'
    monkeypatch.setattr(cli, 'send_shadow_email', lambda message: sent.append(message) or Receipt())
    _write_cli_config(tmp_path, set())
    args = SimpleNamespace(td_config=None, shadow_dir=tmp_path, stock_static=None, email_to=RECIPIENT, subject_prefix=None)
    assert cli._auction_preopen(args, '2026-01-12')['email_status'] == 'sent'
    assert '【09:26 竞价策略】统一组合 · ' in sent[0]['Subject']
    body = sent[0].get_body(preferencelist=('html',)).get_content()
    assert '统一组合仓控' in body and '统一组合·龙虎榜' in body and '双模绿灯' not in body


@pytest.mark.parametrize('standalone,unified', [(False, False), (False, True), (True, False), (True, True)])
def test_preopen_email_switch_matrix(tmp_path, monkeypatch, standalone, unified):
    import json
    from engine_core.strategy_engine import adapters, engine
    from engine_core.sentiment_review.adapters import td_reader
    from types import SimpleNamespace

    cfg = {C6: {'enabled': True, 'email': standalone}, DT: {'enabled': True, 'email': standalone},
           UNIFIED_PORTFOLIO_NAME: {'enabled': True, 'email': unified}}
    (tmp_path / 'strategies.json').write_text(json.dumps(cfg))
    tick = _recorded_auction_ticks()[-1]
    calls = []
    monkeypatch.setattr(td_reader, 'TDReader', lambda **kw: calls.append('TD') or SimpleNamespace())
    monkeypatch.setattr(engine.RegimeHistoryStore, 'before', lambda *args: [{'trade_date': '2026-01-09', 'eod_temp': 30}])
    monkeypatch.setattr(adapters, '_bars', lambda *args: {'2026-01-09': {}})
    monkeypatch.setattr(adapters, '_ticks', lambda *args: {tick['symbol']: tick})
    monkeypatch.setattr(adapters, '_live_names', lambda *args: ({}, 'fixture'))
    monkeypatch.setattr(adapters, '_auction_candidates', lambda *args: [])
    result = adapters.load_live_auction_preopen_inputs('2026-01-12', 'cfg', tmp_path)
    assert bool(calls) == (standalone or unified)
    assert result['unified_only_mail'] == (unified and not standalone)
    assert result['email_strategy_count'] == (2 if standalone or unified else 0)
    if unified and not standalone:
        assert all(s['unified_pillar'] and not s['email_enabled'] for s in result['strategies'])
