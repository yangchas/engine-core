import gzip
import json
from datetime import datetime, timedelta
import ast
import importlib.util
import struct
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / 'services/kpl_feeder'
spec = importlib.util.spec_from_file_location('kpl_feeder_daemon', SERVICE / 'kpl_feeder_daemon.py')
k = importlib.util.module_from_spec(spec)
spec.loader.exec_module(k)


def feeder():
    f = k.KaipanlaTickdFeeder.__new__(k.KaipanlaTickdFeeder)
    f.sleeping = False
    f.today_yyyymmdd = '20261210'
    f.stale_day_drops = f.live_today_packets = f.pc_recalibrations = 0
    f.urgent_pk_codes = set()
    return f


def test_cumulative_main_net_wire():
    sys.path.insert(0, str(SERVICE))
    from proto import schema_pb2
    slot = k.StockSlot('300413')
    slot.pc = slot.px = 10
    for value in (-12345678, 98765432):
        slot.main_net = value
        record = k.encode_tickd_record(slot, k._uvarint(1), 93500, 1, False)
        assert schema_pb2.DataRecord.FromString(record).large_net == value
        record = k.encode_tickd_record(slot, k._uvarint(1), 92400, 1, False)
        assert schema_pb2.DataRecord.FromString(record).large_net == 0


def test_shadow_held_symbols(tmp_path):
    (tmp_path / 'strategies.json').write_text(json.dumps({
        'list': {'enabled': True}, 'dict': {'enabled': True},
        'disabled': {'enabled': False}, 'broken': {'enabled': True},
    }))
    (tmp_path / 'list.json').write_text(json.dumps({'ledger': {'positions': [
        {'symbol': '300413'}, {'symbol': 'invalid'}, {'symbol': '600853'}]}}))
    (tmp_path / 'dict.json').write_text(json.dumps({'ledger': {'positions': {
        '601188': {'qty': 1}, '301010': {'qty': 1}}}}))
    (tmp_path / 'disabled.json').write_text(json.dumps({'ledger': {'positions': [{'symbol': '000001'}]}}))
    (tmp_path / 'broken.json').write_text('{')
    assert k._load_shadow_held_symbols(tmp_path) == {'300413', '600853', '601188', '301010'}


def read_varint(data, pos):
    value = shift = 0
    while True:
        byte = data[pos]; pos += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, pos
        shift += 7


def decode_frame(records):
    frame = k.build_tickd_unix_frame(records, 123456, 7)
    assert struct.unpack('>I', frame[:4])[0] == len(frame) - 4
    header_len = struct.unpack('>I', frame[4:8])[0]
    req = frame[8 + header_len:]
    assert req[:3] == b'\x08\x01\x12'
    length, pos = read_varint(req, 3)
    assert len(req[pos:]) == length
    batch = gzip.decompress(req[pos:])
    return subprocess.run(['protoc', '--decode=dataservice.DataBatch', 'native/tickd/schema.proto'], cwd=ROOT, input=batch, capture_output=True, check=True).stdout.decode()


def test_wire_fields_and_auction_book():
    s = k.StockSlot('002685'); s.name = 'ST test'; s.pc = 10; s.px = 10.5
    s.refresh_limit_rules(); s.pk_active = True
    s.pk_bp = (10.5, 0, 0, 0, 0); s.pk_bv = (100, 23, 0, 0, 0)
    s.pk_ap = (10.5, 0, 0, 0, 0); s.pk_av = (100, 17, 0, 0, 0)
    auction = k.encode_tickd_record(s, k._uvarint(123456), 92400, 1, False)
    s.pk_active = False; s.zt_seal_yuan = 105000
    continuous = k.encode_tickd_record(s, k._uvarint(123456), 93000, 1, False)
    text = decode_frame([auction, continuous])
    assert 'batch_id: "kpl-7"' in text and text.count('symbol: "002685"') == 2
    assert text.count('limit_band_bp: 500') == 2 and text.count('is_st: true') == 2
    assert 'bv2: 23' in text and 'av2: 17' in text and 'bv1: 100' in text
    assert not any(name in text for name in ('inst_vol:', 'inst_amt:', 'large_net:'))


def test_packet_day_gate():
    f = feeder(); c = k.StreamConn('a', '3004')
    assert not f._check_packet_day(c, '')
    assert not f._check_packet_day(c, '20261209')
    assert not f._check_packet_day(c, '')
    assert f._check_packet_day(c, '20261210') and f._check_packet_day(c, '')
    assert f.stale_day_drops == 3 and f.live_today_packets == 2


def test_pc_calibration():
    f = feeder(); ipo = k.StockSlot('300001'); ipo.no_price_limit = True
    f._maybe_calibrate_pc(ipo, 49.3, 393); assert ipo.pc == 10
    ex = k.StockSlot('002685'); ex.pc = 12
    f._maybe_calibrate_pc(ex, 10, 0); assert ex.pc == 10
    assert f.pc_recalibrations == 1 and ex.code in f.urgent_pk_codes


def test_priority_sort():
    f = feeder(); c = k.StreamConn('pk', '2005', param_b=10); c.sock = object()
    f.pk_conns = [c]; f.pk_code_to_conn = {}; f.market = {}
    for code, chg, amt in [('002685', 10, 427000000), ('000001', 10, 10000000), ('000002', 8.6, 900000000)]:
        s = k.StockSlot(code); s.px = 10; s.auc_chg = chg; s.auc_amt = amt; f.market[code] = s
    subscribed = []
    def subscribe(conn, code):
        subscribed.append(code); conn.subscribed_codes.add(code); return True
    f._subscribe_2005_code = subscribe
    f._rebalance_pk_focus_pool(100, 92000)
    assert subscribed[:3] == ['002685', '000001', '000002']


def test_continuous_pool_tiers_capacity_and_rate():
    f = feeder(); c = k.StreamConn('pk', '2005', param_b=6); c.sock = object()
    f.pk_conns = [c]; f.pk_code_to_conn = {}; f.market = {}
    for code, chg, seal, board, amt in [
        ('000001', 0, 0, 0, 900_000_000), ('000002', 0, 1, 0, 100),
        ('000003', 8.3, 0, 0, 100), ('000004', 0, 0, 1, 200),
        ('000005', 0, 0, 0, 800_000_000), ('000006', 0, 0, 0, 700_000_000),
        ('000007', -9, 0, 0, 1),
    ]:
        s = k.StockSlot(code); s.px = 10; s.chg_pct = chg
        s.zt_seal_yuan = seal; s.zt_board = board; s.amt_yuan = amt; f.market[code] = s
    subscribed = []
    def subscribe(conn, code):
        subscribed.append(code); conn.subscribed_codes.add(code); f.pk_code_to_conn[code] = conn; return True
    f._subscribe_2005_code = subscribe
    f._rebalance_pk_focus_pool(100, 132000)
    assert subscribed == ['000007', '000003', '000004', '000002']
    f._rebalance_pk_focus_pool(103, 132000)
    assert subscribed == ['000007', '000003', '000004', '000002', '000001', '000005']
    assert len(c.subscribed_codes) == c.param_b


def test_factor_tags_are_precompiled(monkeypatch):
    s = k.StockSlot('002685'); s.px = 10; s.main_buy = 123
    original = k._uvarint; calls = []
    def record(value):
        calls.append(value); return original(value)
    monkeypatch.setattr(k, '_uvarint', record)
    k.encode_tickd_record(s, original(1), 93000, 1, False)
    assert not set(range(41 * 8, 54 * 8, 8)).intersection(calls)
    s.seeded_only = True; calls.clear()
    k.encode_tickd_record(s, original(1), 93000, 1, False)
    assert 123 not in calls

def test_fail_closed_without_native_dependencies(monkeypatch):
    monkeypatch.setattr(k, 'kpl_auth', None)
    with pytest.raises(RuntimeError, match='kaipanla_plate'):
        k.KaipanlaTickdFeeder(SimpleNamespace())


def test_harness_explicitly_disables_verbose():
    tree = ast.parse((SERVICE / 'kpl_feeder_daemon.py').read_text())
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and node.func.attr == 'create_auth_harness']
    assert len(calls) == 1
    assert any(kw.arg == 'verbose' and isinstance(kw.value, ast.Constant)
               and kw.value.value is False for kw in calls[0].keywords)


def test_seed_connects_with_default_td_address(monkeypatch):
    for name in ('TD_CONFIG', 'TDENGINE_HOST', 'TDENGINE_PORT', 'TDENGINE_USER', 'TDENGINE_PASSWORD'):
        monkeypatch.delenv(name, raising=False)
    captured = {}

    class Connection:
        def cursor(self):
            return self
        def execute(self, query):
            pass
        def fetchall(self):
            return []
        def close(self):
            pass

    def connect(**kwargs):
        captured.update(kwargs)
        return Connection()

    monkeypatch.setitem(sys.modules, 'taos', SimpleNamespace(connect=connect))
    monkeypatch.setitem(sys.modules, 'redis', SimpleNamespace(Redis=lambda **kwargs: SimpleNamespace(get=lambda key: None, keys=lambda pattern: [])))
    monkeypatch.setattr(k.Path, 'exists', lambda self: True)

    def run(args, **kwargs):
        monkeypatch.setattr(sys, 'argv', ['helper', args[-1]])
        exec(args[2], {})
        return SimpleNamespace(stderr='', returncode=0, stdout='{}')

    monkeypatch.setattr(k.subprocess, 'run', run)
    k.load_cobra_static_seed('2026-12-10')
    assert captured == {'host': '127.0.0.1', 'port': 6030, 'user': 'root', 'password': 'taosdata'}


def test_no_forbidden_paths_or_credential():
    forbidden_path = '/home/exedev/' + 'validation'
    forbidden_secret = ''.join(('QFtXfM1plP4q', 'iKjse7VwWgyhGxob'))
    for path in SERVICE.rglob('*'):
        if path.is_file() and '__pycache__' not in path.parts:
            text = path.read_text()
            assert forbidden_path not in text
            assert forbidden_secret not in text


def test_overlap_high_water(monkeypatch):
    from datetime import datetime
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 10, 9, 30, tzinfo=tz)
    monkeypatch.setattr(k, 'datetime', FixedDateTime)
    f = feeder(); f.server_total_3004 = 1; f.args = SimpleNamespace(stride=465)
    f.slot_map_3004 = [{}, {}]; f.market = {}; f.stale_overlap_drops = 0
    f.wal = SimpleNamespace(append_line=lambda *a: None)
    c0 = k.StreamConn('a', '3004', 0, 0); c1 = k.StreamConn('b', '3004', 1, 0)
    def run(conn, amount):
        row = ('002685', '', 0, '', '', 10.0, 0.0, amount, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        monkeypatch.setattr(k, 'fast_parse_3004', lambda _: (0, 1, 1, 0, '20261210', [], [row]))
        f._on_3004(conn, b'')
    run(c0, 1000); run(c1, 900)
    assert f.market['002685'].amt_yuan == 1000 and f.stale_overlap_drops == 1
    run(c1, 1200); assert f.market['002685'].amt_yuan == 1200
    run(c0, 1100); assert f.market['002685'].amt_yuan == 1200 and f.stale_overlap_drops == 2


def test_public_sdk_contract():
    source = (SERVICE / 'kpl_feeder_daemon.py').read_text()
    assert '_challenge.native' not in source
    assert 'engine-next/shared/venv' not in source
    assert 'create_auth_harness(verbose=False)' in source


def test_source_provenance(tmp_path, monkeypatch):
    import json
    from engine_core import tickd_source_meta as meta
    monkeypatch.setenv('CORE_DATA_ROOT', str(tmp_path))
    path = tmp_path / 'tickd_source_registry.jsonl'
    assert meta.default_registry_path() == path
    assert meta.has_full_5level_orderbook('2026-12-10') is None
    redis = SimpleNamespace(get=lambda key: json.dumps({'trade_date': '20261210', 'active_source': 'redis', 'capabilities': {'orderbook_coverage': 'full_5level'}}))
    assert meta.has_full_5level_orderbook('20261210', redis_client=redis) is True
    meta.record_source_provenance({'trade_date': '2026-12-10', 'active_source': 'kpl'})
    assert meta.has_full_5level_orderbook('20261210', redis_client=redis) is False
    meta.record_source_provenance({'trade_date': '20261210', 'active_source': 'rabbit', 'capabilities': {'orderbook_coverage': 'full_5level'}})
    assert meta.get_trade_date_source('2026-12-10')['active_source'] == 'rabbit'
    assert meta.has_full_5level_orderbook('20261210') is True
    for invalid in ('20260230', '2026-1-01', '', '2026-12-10x'):
        with pytest.raises(ValueError): meta.normalize_trade_date(invalid)
    with pytest.raises(ValueError): meta.record_source_provenance({'trade_date': '20261210'})


def test_schema_hash():
    import hashlib
    assert (SERVICE / 'proto/SCHEMA_SHA256').read_text() == hashlib.sha256((ROOT / 'native/tickd/schema.proto').read_bytes()).hexdigest() + '\n'


def test_release_smoke_failure_preserves_current(tmp_path):
    import os
    root = tmp_path / 'service'; root.mkdir()
    (root / 'current').symlink_to('old-release')
    env = dict(os.environ, KPL_FEEDER_ROOT=str(root), KPL_FEEDER_VENV_PY='/bin/false')
    result = subprocess.run(['bash', str(SERVICE / 'deploy/release.sh')], env=env, capture_output=True, text=True)
    assert result.returncode != 0
    assert (root / 'current').readlink() == Path('old-release')
    assert list((root / 'releases').iterdir()) == []


def test_schema_roundtrip_all_fields():
    sys.path.insert(0, str(SERVICE))
    from proto import schema_pb2
    s = k.StockSlot('002685')
    s.pc = 10; s.px = 11; s.open_px = 9; s.high_px = 12; s.low_px = 8
    s.amt_yuan = 5000; s.vol_lots = 100; s.main_net = -1234567
    s.main_buy = 2000000; s.main_sell = 3234567; s.turn_real = 12.34; s.real_mcap = 8800000000
    s.auc_net_yuan = -22939533; s.auc_net_valid = True; s.auc_amt = 103027900; s.amt_2m = 8949526
    s.auc_vr = 3.45; s.speed_pct = -1.85; s.vol_ratio = 2.50; s.zt_board = 3
    s.last_emitted_amt = 1000; s.last_emitted_vol = 10; s.last_emitted_mnet = 100
    s.pk_active = True; s.pk_ap = (11., 12., 13., 14., 15.); s.pk_bp = (9., 8., 7., 6., 5.)
    s.pk_av = (1, 2, 3, 4, 5); s.pk_bv = (6, 7, 8, 9, 10)
    s.limit_up = 12; s.limit_down = 8; s.is_st = True; s.no_price_limit = True
    s.rebuild_proto_tail()
    rec = k.encode_tickd_record(s, k._uvarint(123456), 93000, 1, True)
    frame = k.build_tickd_unix_frame([rec], 123456, 7)
    header_len = struct.unpack('>I', frame[4:8])[0]
    request = schema_pb2.DataRequest.FromString(frame[8 + header_len:])
    batch = schema_pb2.DataBatch.FromString(gzip.decompress(request.compressed_data))
    expected = {'tss': 123456, 'lp': 11, 'o': 9, 'h': 12, 'l': 8, 'lc': 10, 'a': 5000, 'v': 100, 'p': 0,
                'symbol': '002685', 'exchange': s.exchange, 'market': s.market, 'inst_vol': 90, 'inst_amt': 4000,
                'large_net': -1234667, 'limit_up': 12, 'limit_down': 8, 'limit_band_bp': 0, 'no_price_limit': True, 'is_st': True}
    for i in range(5):
        for prefix, values in [('ap', s.pk_ap), ('bp', s.pk_bp), ('av', s.pk_av), ('bv', s.pk_bv)]:
            expected[f'{prefix}{i + 1}'] = values[i]
    expected.update(main_buy=2000000, main_sell=3234567, main_net=-1234567, turn_real_bp=1234, real_mcap_yuan=8800000000, auc_vr_bp=345, speed_bp=-185, vol_ratio_bp=250, zt_board=3, kpl_ext_flags=511)
    expected.update(auction_net_yuan=-22939533, auc_amt_yuan=103027900, kpl_amt_2m_yuan=8949526)
    assert len(expected) == 53
    assert {field.name: getattr(batch.records[0], field.name) for field in batch.records[0].DESCRIPTOR.fields} == expected
    assert batch.batch_id == 'kpl-7' and batch.sent_at == 123456
    s.no_price_limit = False; s.limit_band_bp = 500; s.rebuild_proto_tail()
    rec = k.encode_tickd_record(s, k._uvarint(1), 93000, 1, False)
    assert schema_pb2.DataRecord.FromString(rec).limit_band_bp == 500


def test_guardian_reload_wiring():
    source = (SERVICE / 'kpl_feeder_daemon.py').read_text()
    assert 'signal.signal(signal.SIGHUP, _on_sig)' in source
    assert 'reload_sighup' in source
    assert not (SERVICE / 'deploy/kpl-feeder-reload.timer').exists()
    assert not (SERVICE / 'deploy/kpl-feeder-reload.service').exists()
    assert 'kpl-feeder-reload' not in (SERVICE / 'tickd-switch.sh').read_text()


def test_2103_auction_net_independent(monkeypatch):
    feeder = object.__new__(k.KaipanlaTickdFeeder)
    feeder.market = {}; feeder.slot_map_2103 = {}
    feeder._check_packet_day = lambda c, day: True
    c = SimpleNamespace(full_frames=0, delta_frames=0, rows_rx=0)
    response = {'items': [{'stock_id': '002685', 'auction_net_amount_raw': '-22939533'}]}
    monkeypatch.setattr(k, 'kgc', SimpleNamespace(parse_da_ban_stock_list_response=lambda body: response))
    feeder._on_2103(c, b'')
    slot = feeder.market['002685']
    assert slot.auc_net_yuan == -22939533 and slot.auc_net_valid and slot.main_net == 0
    slot.seeded_only = True
    assert k.kpl_ext_flags(slot) == k.KPL_FLAG_AUC_NET
    response['items'][0]['auction_net_amount_raw'] = 0
    feeder._on_2103(c, b'')
    assert slot.auc_net_valid and slot.auc_net_yuan == 0


def test_exact_limit_up_board_count():
    assert [k.resolve_exact_lb_days(pid) for pid in range(1, 5)] == [1, 2, 3, 4]
    assert k.resolve_exact_lb_days(5, '6连板') == 6
    assert k.resolve_exact_lb_days(5, lt_tag='7连板') == 7
    assert k.resolve_exact_lb_days(2, '3天2板') == 2
    assert k.resolve_exact_lb_days(5, '7天3板') == 5
    assert k.resolve_exact_lb_days(5) == 5


def test_ladder_records_cleanup_and_snapshot(monkeypatch, tmp_path):
    f = feeder(); f.market = {}; f.slot_map_2120 = {i: {} for i in range(1, 6)}
    f.slot_map_2121 = {i: {} for i in range(1, 6)}; f.zt_2120_records = {}; f.zt_2121_records = {}
    c = k.StreamConn('zt', '2120', 5); b = k.StreamConn('pb', '2121', 2)
    response = {'day': '20261210', 'items': [{'stock_id': '000001', 'stock_name': 'A', 'zt_state': '6连板', 'zt_turnover': 100, 'price': 10}]}
    monkeypatch.setattr(k, 'kgc', SimpleNamespace(parse_limit_up_ladder_response=lambda _: response))
    f._on_2120(c, b''); assert f.market['000001'].zt_board == 6
    response['items'] = [{'stock_id': '000001', 'state': 2}, {'stock_id': '920670', 'state': 2}, {'stock_id': '000002', 'zt_max_turnover': 5}]
    f._on_2121(b, b'')
    payload = k.build_zt_live_payload('20261210', datetime(2026, 12, 10, 15), f.zt_2120_records, f.zt_2121_records, 5, 5)
    assert [r['symbol'] for r in payload['broken_rows']] == ['000002']
    assert [r['symbol'] for r in payload['failed_promote_rows']] == ['000002']
    assert payload['ladder_sentiment']['max_board'] == 6
    assert payload['ladder_sentiment']['seal_rate'] == .5
    response['items'] = []
    f._on_2120(c, b'')
    assert f.market['000001'].zt_board == f.market['000001'].zt_seal_yuan == 0
    assert '000001' not in f.zt_2120_records


def test_3004_clears_broken_board(monkeypatch):
    f = feeder(); f.server_total_3004 = 1; f.args = SimpleNamespace(stride=465)
    f.slot_map_3004 = {0: {}}; f.market = {}; f.stale_overlap_drops = 0; f.zt_2120_records = {}
    f.wal = SimpleNamespace(append_line=lambda *a: None)
    s = k.StockSlot('002685'); s.pc = 10; s.pc_exact = True; s.refresh_limit_rules(); s.zt_board = 2; s.zt_seal_yuan = 0
    f.market[s.code] = s; f.zt_2120_records[s.code] = {'pid': 2}
    c = k.StreamConn('a', '3004', 0, 0)
    def run(price):
        row = ('002685', '', 0, '', '', price, 0.0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        monkeypatch.setattr(k, 'fast_parse_3004', lambda _: (0, 1, 1, 0, '20261210', [], [row]))
        f._on_3004(c, b'')
    run(s.limit_up); assert s.zt_board == 2
    run(s.limit_up - .02); assert s.zt_board == s.zt_seal_yuan == 0
    assert s.code not in f.zt_2120_records


def test_restore_q2_and_publish(tmp_path):
    class Redis:
        def smembers(self, key):
            assert key == 'q2:active:20261210'
            return {'002685'}
        def pipeline(self, transaction=False): return self
        def hmget(self, key, *fields):
            assert key == 'q2:002685'
            return self
        def execute(self):
            return [['10000', '10500', '11000', '9900', '1000', '10', '-100', '200', '-50', '30', str(k.KPL_FLAG_AUC_NET)]]
        def set(self, key, value, ex): self.saved = (key, json.loads(value), ex)
    f = feeder(); f.market = {}; f._redis_client = None; client = Redis()
    assert f._restore_from_redis_q2(client) == 1
    s = f.market['002685']
    assert (s.pc, s.px, s.high_px, s.low_px) == (10, 10.5, 11, 9.9)
    assert (s.amt_yuan, s.vol_lots, s.main_net, s.auc_amt, s.auc_net_yuan, s.amt_2m) == (1000, 10, -100, 200, -50, 30)
    assert (s.last_emitted_amt, s.last_emitted_vol, s.last_emitted_mnet) == (1000, 10, -100)
    assert s.auc_net_valid and not s.seeded_only
    sys.path.insert(0, str(SERVICE))
    from proto import schema_pb2
    record = schema_pb2.DataRecord.FromString(k.encode_tickd_record(s, k._uvarint(1), 93000, 1, True))
    assert (record.inst_vol, record.inst_amt, record.large_net) == (0, 0, 0)
    f.today_iso = '2026-12-10'; f.conns = []; f.zt_2120_records = {}; f.zt_2121_records = {}
    assert f._publish_zt_live(datetime(2026, 12, 10, 12), client)
    assert client.saved[0] == 'core:kpl:zt_live:2026-12-10' and client.saved[2] == 604800
    assert client.saved[1]['today'] == '20261210'


def test_redis_recovery_empty_and_failure(capsys):
    class Empty:
        def smembers(self, key): return set()
    class Broken:
        def smembers(self, key): raise RuntimeError('unavailable')
    f = feeder(); f.market = {}
    assert f._restore_from_redis_q2(Empty()) == 0
    assert f._restore_from_redis_q2(Broken()) == 0
    assert capsys.readouterr().out.count('[SEED_WARN]') == 2


def test_flush_only_status(tmp_path):
    f = feeder(); f.status_path = tmp_path / 'status.json'
    f._publish_zt_live = lambda now: True
    f.build_status = lambda: {'status': 'running'}
    f._flush_disk_artifacts(force=True)
    assert [p.name for p in tmp_path.iterdir()] == ['status.json']
    assert json.loads(f.status_path.read_text()) == {'status': 'running'}

@pytest.mark.parametrize(('stamp', 'expected'), [
    ('2026-12-10T09:03:59', False), ('2026-12-10T09:04:00', True),
    ('2026-12-10T12:00:00', True), ('2026-12-10T15:10:00', True),
    ('2026-12-10T15:10:01', False), ('2026-12-12T10:00:00', False),
])
def test_connect_window(stamp, expected):
    assert k.is_active_connect_window(datetime.fromisoformat(stamp), set()) is expected
    assert k.is_active_connect_window(datetime.fromisoformat(stamp), set(), force_awake=True)


def test_sleep_closes_connections_and_preserves_last_publish(tmp_path, monkeypatch):
    monkeypatch.setattr(k, 'kpl_auth', SimpleNamespace(create_auth_harness=lambda **kw: SimpleNamespace(alloc_cursor=0, _arena_mark=0)))
    monkeypatch.setattr(k, 'kgc', SimpleNamespace(load_mtls_context=lambda: (None, None)))
    monkeypatch.setattr(k.KaipanlaTickdFeeder, '_seed_universe_and_checkpoint', lambda self: None)
    args = k.build_arg_parser().parse_args(['--runtime-dir', str(tmp_path), '--tickd-sock', ''])
    f = k.KaipanlaTickdFeeder(args)
    class Sock:
        closed = False
        def close(self): self.closed = True
    sockets = [Sock() for _ in f.conns]
    for c, sock in zip(f.conns, sockets): c.sock = sock
    class Redis:
        def __init__(self): self.writes = []
        def set(self, key, value, ex): self.writes.append((key, value))
    redis = Redis(); f._redis_client = redis; f.sleeping = False; f._had_2120_today = True
    now = datetime(2026, 12, 10, 15, 10, 1, tzinfo=k.SHANGHAI)
    f._enter_sleep(now)
    assert all(sock.closed for sock in sockets)
    assert all(c.sock is None for c in f.conns)
    assert len(redis.writes) == 1
    before = redis.writes[:]
    f._flush_disk_artifacts(force=True)
    assert redis.writes == before
    status = json.loads(f.status_path.read_text())
    assert status['status'] == 'sleeping' and status['live_conns'] == '0/35'
    calls = []
    monkeypatch.setattr(f, 'connect_all_initial', lambda: calls.append('connected'))
    f._wake_from_sleep(now)
    assert calls == ['connected'] and not f.sleeping
    assert json.loads(f.status_path.read_text())['status'] == 'running'
    f.sel.close()


def test_calendar_loading_and_fallback(tmp_path):
    (tmp_path / 'trade_dates.json').write_text(json.dumps(['2026-12-10', '2026-12-14']))
    dates = k.load_trade_dates(tmp_path)
    assert not k.is_trading_day('2026-12-11', dates)
    assert k.is_trading_day('2027-01-04', dates)
    (tmp_path / 'trade_dates.json').unlink()
    (tmp_path / 'trade_calendar').mkdir()
    (tmp_path / 'trade_calendar/calendar.json').write_text(json.dumps({'days': [{'d': '2026-12-10', 't': 1}, {'d': '2026-12-11', 't': 0}]}))
    assert k.load_trade_dates(tmp_path) == {'2026-12-10'}
