import gzip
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
    f.today_yyyymmdd = '20261210'
    f.stale_day_drops = f.live_today_packets = f.pc_recalibrations = 0
    f.urgent_pk_codes = set()
    return f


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


def test_wal_window(tmp_path):
    path = tmp_path / 'wal.gz'; wal = k.StreamingGzipWAL(path)
    wal.append_line('before\n', 91459); wal.append_line('first\n', 91500)
    wal.append_line('last\n', 95000); wal.flush(); size = path.stat().st_size
    wal.append_line('late\n', 95001); wal.flush()
    assert wal.rows_logged == 2 and path.stat().st_size == size
    wal.close()
    assert gzip.open(path, 'rt').read() == 'first\nlast\n'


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


def test_fail_closed_without_native_dependencies(monkeypatch):
    monkeypatch.setattr(k, 'emu', None)
    with pytest.raises(RuntimeError, match='kaipanla_plate'):
        k.KaipanlaTickdFeeder(SimpleNamespace())


def test_harness_explicitly_disables_verbose():
    tree = ast.parse((SERVICE / 'kpl_feeder_daemon.py').read_text())
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and node.func.attr == 'AuthSignHarness']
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
    forbidden_secret = 'QFtXfM1plP4q' + 'iKjse7VwWgyhGxob'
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
