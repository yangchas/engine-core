"""ChiNext first-board strategy contract."""
from types import SimpleNamespace


def test_cyb_mail_marks_first_two_candidates_primary():
    import json
    from pathlib import Path
    from engine_core.strategy_engine.mailer import build_lkl_0924_email, RECIPIENT

    rows = json.loads((Path(__file__).parent / 'fixtures/real/baostock_stock_basic_2026-10-29_0454.json').read_text())['rows']
    stocks = [(r[0].split('.')[-1], r[1]) for r in rows if r[0].split('.')[-1].startswith(('300', '301')) and r[1]][:3]
    evidence = [{'symbol': symbol, 'name': name, 'rank': rank} for rank, (symbol, name) in enumerate(stocks, 1)]
    payload = {'pillars': {'cyb_20cm_space_1b': {'enabled': True, 'evidence': evidence}}}
    body = build_lkl_0924_email('2026-11-30', payload, recipients=[RECIPIENT]).get_body(preferencelist=('plain',)).get_content()
    for rank, (symbol, name) in enumerate(stocks, 1):
        assert f"{'主选' if rank <= 2 else '备选'} {name} {symbol}" in body


def test_cyb_gate_is_strict_and_disabled_by_default():
    from engine_core.strategy_engine.engine import spec_by_name
    from engine_core.strategy_engine.regime import CybSpace1bRegime

    spec = spec_by_name()['cyb_20cm_space_1b']
    assert not spec.enabled
    assert spec.cost_bps == 40.0
    assert spec.strict_buy_quotes and spec.strict_execution_fallback
    for bucket in ('EQUAL_PREV', 'BELOW_PREV', 'NO_PRIOR', None):
        assert CybSpace1bRegime().detect(SimpleNamespace(lkl_meta={'height_vs_brk4_bucket': bucket})).target_exposure == 0
    active = CybSpace1bRegime().detect(SimpleNamespace(lkl_meta={'height_vs_brk4_bucket': 'ABOVE_PREV'}))
    assert active.target_exposure == 1.0 and active.max_single_weight == 0.5


def test_board_filter_on_real_stock_catalog():
    import json
    from pathlib import Path
    from engine_core.strategy_engine.lkl import is_cyb_permitted

    rows = json.loads((Path(__file__).parent / 'fixtures/real/baostock_stock_basic_2026-10-29_0454.json').read_text())['rows']
    seen = set()
    for row in rows:
        symbol, name = row[0].split('.')[-1], row[1]
        if symbol.startswith(('00', '60', '688', '689', '8', '4', '92', '300', '301')):
            expected = (symbol.startswith(('300', '301')) and bool(name.strip()) and 'ST' not in name.upper()
                        and '退' not in name and not name.upper().startswith(('N', 'C')))
            assert is_cyb_permitted(symbol, name) == expected
            if expected:
                assert not is_cyb_permitted(symbol, name, (symbol,))
            seen.add(symbol[:3])
    assert {'300', '301', '688'} <= seen


def test_disabled_three_strategies_do_not_connect():
    from pathlib import Path
    from engine_core.strategy_engine.adapters import load_live_lkl_0924_inputs

    payload = load_live_lkl_0924_inputs('2026-12-09', '/nonexistent/td-config', Path(__file__).parent)
    assert not payload['enabled'] and not payload['pillars']
