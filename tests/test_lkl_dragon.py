"""Fail-closed checks for the dragon strategy's missing context."""
from types import SimpleNamespace
import pytest


def test_lkl_live_entrypoints_are_available():
    from engine_core.strategy_engine.adapters import load_live_lkl_0924_inputs, load_eod_lkl_watch_summary
    from engine_core.strategy_engine.mailer import build_lkl_0924_email

    assert all(callable(f) for f in (load_live_lkl_0924_inputs, load_eod_lkl_watch_summary, build_lkl_0924_email))


def test_lkl_strategies_are_registered_disabled():
    from engine_core.strategy_engine.engine import spec_by_name

    specs = spec_by_name()
    for name in ('lkl_space_dragon', 'lkl_first_break_rebound'):
        assert specs[name].enabled is False
        assert specs[name].strict_buy_quotes and specs[name].strict_execution_fallback


def test_missing_lkl_context_disables_both_pillars():
    from engine_core.strategy_engine.regime import LklFirstBreakRegime, LklSpaceDragonRegime

    snapshot = SimpleNamespace(lkl_meta=None)
    for detector, label in ((LklSpaceDragonRegime(), 'LKL_A_OFF'),
                            (LklFirstBreakRegime(), 'LKL_B_OFF')):
        decision = detector.detect(snapshot)
        assert decision.label == label
        assert decision.target_exposure == 0


def test_missing_yesterday_close_requires_exit():
    from engine_core.strategy_engine.contracts import Position, RegimeDecision, SelectionResult
    from engine_core.strategy_engine.portfolio import EodLuHoldPortfolioPolicy

    snapshot = SimpleNamespace(trade_date='2026-12-09', lkl_meta=None)
    position = Position('000001', 100, 10, '2026-12-08', 'test')
    regime = RegimeDecision('LKL_A_OFF', 0, 0, {}, ())
    intents = EodLuHoldPortfolioPolicy().plan(snapshot, regime, SelectionResult((), (), {}), (position,))
    assert [(intent.side, intent.reason) for intent in intents] == [('SELL', 'LUHOLD_BREAK_EXIT')]


@pytest.mark.parametrize('change, floor, accepted', [
    (-4.79, None, False),
    (-3.0, None, True),
    (-2.44, None, True),
    (-4.79, -5.0, True),
])
def test_space_dragon_change_floor(change, floor, accepted):
    from engine_core.strategy_engine.selector import LklSpaceDragonSelector

    candidate = {'symbol': '000001', 'name': 'Example', 'lb_t1': 3,
                 'amt_t1_yi': 6.0, 'px_24': 10.0, 'chg_24': 0.0,
                 'limit_pct': 10, 'limit_up_t': 11.0, 'limit_state_24': 0,
                 'd_chg_20_24': change}
    snapshot = SimpleNamespace(lkl_meta={'mkt_max_lb_t1': 3},
                               lkl_space_candidates=[candidate])
    selector = LklSpaceDragonSelector() if floor is None else LklSpaceDragonSelector(min_d_chg_20_24=floor)
    result = selector.select(snapshot)
    assert bool(result.picks) is accepted


def test_real_daily_fixture_context_and_board_filter():
    import gzip
    import json
    from pathlib import Path
    from engine_core.strategy_engine.lkl import compute_lkl_context, is_lkl_permitted

    root = Path(__file__).parent / 'fixtures' / 'real'
    with gzip.open(root / 'core_artifacts/c522/daily_kline/2026-10-23/formal/rows.jsonl.gz', 'rt') as stream:
        rows = [json.loads(line) for line in stream]
    with (root / 'baostock_stock_basic_2026-10-29_0454.json').open() as stream:
        static = json.load(stream)['rows']
    names = {r[0].split('.')[-1]: r[1] for r in static if r[4] == '1'}
    bars = {r['symbol']: r for r in rows}
    ctx = compute_lkl_context({'2026-10-23': bars}, ['2026-10-23'], names)
    assert ctx['held_prev_close_lu']['000001'] is False
    assert ctx['mkt_ge80_10d_cnt_t1'] is None
    assert not ctx['space_pre'] and not ctx['break_pre']
    with (root / 'td_stock_static_2026-11-16_688827_1341.json').open() as stream:
        star = json.load(stream)['rows'][0]
    assert not is_lkl_permitted(star[4], json.loads(star[-1])['name'])
    assert not is_lkl_permitted('000001', names['000001'], ('000001',))


def test_regime_boundaries():
    from engine_core.strategy_engine.regime import LklSpaceDragonRegime, LklFirstBreakRegime
    for bucket, expected in [('BELOW_PREV', 'LKL_A_OFF'), ('EQUAL_PREV', 'LKL_A_ON'),
                             ('ABOVE_PREV', 'LKL_A_ON'), ('NO_PRIOR', 'LKL_A_ON')]:
        assert LklSpaceDragonRegime().detect(SimpleNamespace(lkl_meta={'height_vs_brk4_bucket': bucket})).label == expected
    for count, expected in [(0, 'LKL_B_ON'), (2, 'LKL_B_ON'), (3, 'LKL_B_OFF'), (None, 'LKL_B_OFF')]:
        assert LklFirstBreakRegime().detect(SimpleNamespace(lkl_meta={'mkt_ge80_10d_cnt_t1': count})).label == expected


def test_disabled_lkl_does_not_open_td_connection():
    from pathlib import Path
    from engine_core.strategy_engine.adapters import load_live_lkl_0924_inputs

    payload = load_live_lkl_0924_inputs('2026-12-09', '/nonexistent/td-config', Path(__file__).parent)
    assert payload['enabled'] is False
    assert payload['pillars'] == {}
    assert payload['space_held_status'] == []


def test_lkl_mail_operation_discipline():
    from engine_core.strategy_engine.mailer import build_lkl_0924_email, RECIPIENT

    pillars = {name: {'enabled': True} for name in
               ('lkl_space_dragon', 'lkl_first_break_rebound')}
    message = build_lkl_0924_email('2026-12-09', {'pillars': pillars}, recipients=[RECIPIENT])
    body = message.get_body(preferencelist=('plain',)).get_content()
    assert '收盘涨停格局持有，首次断板次日 09:45 卖出。' in body
    assert '次日 09:45 卖出落袋。' in body
    assert body.count('挂涨停价限价单扫盘集合竞价买入') == 2


def test_lkl_mail_warns_only_above_serious_anomaly_threshold():
    from engine_core.strategy_engine.mailer import build_lkl_0924_email, RECIPIENT

    for ret, expected in ((88.5, True), (60.0, False)):
        evidence = [{'rank': 1, 'ret_10d_t1': ret}]
        pillars = {name: {'enabled': True, 'evidence': evidence} for name in
                   ('lkl_space_dragon', 'lkl_first_break_rebound')}
        msg = build_lkl_0924_email('2026-12-09', {'pillars': pillars}, recipients=[RECIPIENT])
        body = msg.get_body(preferencelist=('plain',)).get_content()
        assert body.count('严重异动红线预警') == (2 if expected else 0)


@pytest.mark.parametrize('guardian', [False, True])
@pytest.mark.parametrize('stock_static', [None, '/tmp/static.json'])
def test_eod_email_watch_stock_static(tmp_path, monkeypatch, capsys, guardian, stock_static):
    import io
    import json
    import sys
    from engine_core.strategy_engine import cli
    from engine_core.sentiment_review.adapters import td_reader
    from engine_core.report_mailer import SendReceipt

    day = '2026-12-10'
    names = ('tld_auction_lift', 'lkl_space_dragon')
    (tmp_path / 'strategies.json').write_text(json.dumps({name: {'enabled': True} for name in names}))
    for name in names:
        (tmp_path / f'{name}.json').write_text(json.dumps({'last_eod_date': day}))
        for suffix in ('.jsonl', '.eod.jsonl'):
            (tmp_path / f'{name}{suffix}').write_text(json.dumps({'trade_date': day}) + '\n')

    class Reader:
        def __init__(self, config):
            assert config == 'cfg'
        def read(self, *args):
            return []

    monkeypatch.setattr(td_reader, 'TDReader', Reader)
    monkeypatch.setattr(cli, 'update_macro_regime_history', lambda *args, **kwargs: None)
    monkeypatch.setattr(cli, '_record_market_evolution_safe', lambda *args, **kwargs: None)
    monkeypatch.setattr(cli, '_write_daily_summary', lambda *args: None)
    calls = []
    def watch(kind):
        def load(trade_date, config, root, static):
            calls.append((kind, trade_date, config, root, static))
            return {'kind': kind}
        return load
    monkeypatch.setattr(cli, 'load_eod_tld_watch_summary', watch('tld'))
    monkeypatch.setattr(cli, 'load_eod_lkl_watch_summary', watch('lkl'))
    def build(trade_date, records, **kwargs):
        assert records[names[0]]['eod_tld_watch'] == {'kind': 'tld'}
        assert records[names[1]]['eod_lkl_watch'] == {'kind': 'lkl'}
        return records
    monkeypatch.setattr(cli, 'build_eod_shadow_email', build)
    monkeypatch.setattr(cli, 'send_shadow_email', lambda message: SendReceipt('sent', 1, 123, 0.1, None))
    args = (['guardian-run', '--mode', 'eod'] if guardian else ['shadow-eod'])
    args += ['--trade-date', day, '--td-config', 'cfg', '--shadow-dir', str(tmp_path),
             '--email-to', '412826313@qq.com']
    if stock_static:
        args += ['--stock-static', stock_static]
    if guardian:
        monkeypatch.setattr(sys, 'stdin', io.StringIO('{}'))
    result = cli.main(args)
    if guardian:
        assert result == 0
        response = json.loads(capsys.readouterr().out)
        assert response['status'] == 'ok' and response['email_status'] == 'sent'
    else:
        assert result['status'] == 'sent'
    assert calls == [(kind, day, 'cfg', tmp_path, stock_static) for kind in ('tld', 'lkl')]
