from datetime import datetime
from dataclasses import FrozenInstanceError
import importlib.util
from pathlib import Path

import pytest

from engine_core import kpl_factors as f

spec = importlib.util.spec_from_file_location('kpl_feeder_daemon', Path(__file__).resolve().parents[1] / 'services/kpl_feeder/kpl_feeder_daemon.py')
k = importlib.util.module_from_spec(spec)
spec.loader.exec_module(k)


def test_flags_and_parse():
    for name in ('L2_FLOW', 'CHIP_MCAP', 'MOMENTUM', 'AUC_VR', 'ZT_BOARD', 'EXACT_5LEVEL', 'AUC_NET', 'AUC_AMT', 'KPL_AMT_2M'):
        assert getattr(f, 'KPL_FLAG_' + name) == getattr(k, 'KPL_FLAG_' + name)
    assert f.parse_q2_kpl_factors('a', {}) is None
    assert f.parse_q2_kpl_factors('a', {'kflg': '0'}) is None
    data = dict(zip(f.Q2_KPL_FIELDS, ['100', '200', '-100', '123', '500', '234', '-56', '345', '1', '63']))
    s = f.parse_q2_kpl_factors('a', data)
    assert (s.main_buy_yuan, s.main_sell_yuan, s.main_net_yuan) == (100, 200, -100)
    assert (s.turn_real_pct, s.real_mcap_yuan, s.auc_vr, s.speed_pct, s.vol_ratio, s.zt_board) == (1.23, 500, 2.34, -0.56, 3.45, 1)
    assert all((s.has_l2_flow, s.has_chip_mcap, s.has_momentum, s.has_auc_vr, s.has_zt_board, s.has_exact_5level_book))
    assert s.to_dict()['main_net_yuan'] == -100
    with pytest.raises(FrozenInstanceError):
        s.symbol = 'b'
    data['kflg'] = '7'
    s = f.parse_q2_kpl_factors('a', data)
    assert s.auc_vr is None and s.zt_board == 0 and not s.has_exact_5level_book
    del data['mbuy']
    assert f.parse_q2_kpl_factors('a', data).main_buy_yuan is None
    assert f.parse_q2_kpl_factors('a', {b'kflg': b'1', b'mnet': b'-3'}).main_net_yuan == -3


def test_pipeline():
    class Client:
        def __init__(self): self.calls = []
        def smembers(self, key):
            assert key == 'q2:active:20261210'
            return {b'a', b'b'}
        def pipeline(self, transaction):
            assert transaction is False
            self.calls.append('pipeline')
            return self
        def hmget(self, key, *fields):
            assert fields == f.Q2_KPL_FIELDS
            self.calls.append(key)
        def execute(self):
            return [[None] * 9 + [b'1'] + [None] * 3 if key == 'q2:a' else [None] * 13 for key in self.calls[1:]]
    client = Client()
    assert list(f.fetch_live_kpl_factors(trade_date='2026-12-10', redis_client=client)) == ['a']
    assert client.calls == ['pipeline', 'q2:a', 'q2:b']


def test_default_client_is_closed(monkeypatch):
    import redis

    class Client:
        closed = False
        def close(self): self.closed = True

    client = Client()
    urls = []
    monkeypatch.delenv('REDIS_URL', raising=False)
    monkeypatch.setattr(redis.Redis, 'from_url', lambda url, **kwargs: urls.append(url) or client)
    assert f.fetch_live_kpl_factors([]) == {}
    assert urls == ['redis://127.0.0.1:6379/0']
    assert client.closed


def test_archiver_round_trip(tmp_path):
    s = k.StockSlot('002685'); s.main_net = -1234567; s.turn_real = 1.23
    s.auc_net_yuan = -22939533; s.auc_net_valid = True; s.auc_amt = 103027900; s.amt_2m = 8949526
    archiver = k.KplFactorSnapshotArchiver(tmp_path)
    for minute in (20, 24):
        archiver.capture(datetime(2026, 12, 10, 9, minute, tzinfo=k.SHANGHAI), {s.code: s})
    summaries = f.load_pit_kpl_snapshot('20261210', factors_dir=tmp_path)
    assert [(v['slice'], v['row_count']) for v in summaries] == [('09:20:00', 1), ('09:24:00', 1)]
    row = f.load_pit_kpl_snapshot('2026-12-10', '09:24:00', factors_dir=tmp_path)['002685']
    assert row['mnet'] == -1234567 and row['main_net_yuan'] == -1234567 and row['turn_real_pct'] == 1.23
    assert (row['auction_net_yuan'], row['auc_amt_yuan'], row['kpl_amt_2m_yuan']) == (-22939533, 103027900, 8949526)
    assert row['has_auc_net'] and row['has_auc_amt'] and row['has_kpl_amt_2m']
    assert row['auc_vr'] is None and row['has_l2_flow'] is True
    assert f.load_pit_kpl_snapshot('20261210', '09:25:05', factors_dir=tmp_path) == {}
    assert f.load_pit_kpl_snapshot('20261211', factors_dir=tmp_path) == []


def test_new_auction_capabilities():
    flags = f.KPL_FLAG_AUC_NET | f.KPL_FLAG_AUC_AMT | f.KPL_FLAG_KPL_AMT_2M
    s = f.parse_q2_kpl_factors('002685', {'kflg': flags, 'amnet': '-22939533', 'aamt': '103027900', 'kamt2m': '8949526'})
    assert (s.auction_net_yuan, s.auc_amt_yuan, s.kpl_amt_2m_yuan) == (-22939533, 103027900, 8949526)
    assert s.has_auc_net and s.has_auc_amt and s.has_kpl_amt_2m


def test_new_capabilities_missing_and_zero():
    s = f.parse_q2_kpl_factors('a', {'kflg': f.KPL_FLAG_AUC_NET, 'amnet': '0', 'aamt': '9', 'kamt2m': '8'})
    assert s.auction_net_yuan == 0 and s.has_auc_net
    assert s.auc_amt_yuan is None and s.kpl_amt_2m_yuan is None
    assert not s.has_auc_amt and not s.has_kpl_amt_2m
