import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from engine_core.guardian import feed_health, startup

TZ = ZoneInfo('Asia/Shanghai')
NOW = datetime(2026, 12, 10, 10, 0, tzinfo=TZ)


class RedisRead:
    def __init__(self, now=NOW, count=5200):
        self.now, self.count = now, count

    def get(self, key):
        return None

    def hmget(self, key, *fields):
        return [str(int(self.now.timestamp() * 1000)), '5200', '0']

    def scard(self, key):
        return self.count


@pytest.fixture
def probe(tmp_path, monkeypatch):
    source = {'active_source': 'kpl_unix', 'capabilities': {'orderbook_coverage': 'full_5level'}}
    monkeypatch.setattr(feed_health, 'get_trade_date_source', lambda *a, **kw: source)
    path = tmp_path / 'status.json'
    def run(*, now=NOW, runtime=NOW, count=5200, feeder=None):
        data = {'status': 'running', 'live_conns': '24/24', 'rss_mb': 80,
                'unicorn_heap_delta_bytes': 0, 'updated_at': now.isoformat()}
        data.update(feeder or {})
        path.write_text(json.dumps(data))
        return feed_health.probe_market_feed('2026-12-10', now=now, redis_client=RedisRead(runtime, count), feeder_status_path=path)
    return run, source


def test_healthy_and_live_faults(probe):
    run, source = probe
    result = run()
    assert result['status'] == 'ok' and result['active_source'] == 'kpl_unix'
    assert result['feeder']['live_conns'] == 24
    assert 'q2_active_low' in run(count=10)['reasons']
    source['active_source'] = 'rabbitmq'
    assert 'wall_lag_exceeded' in run(runtime=NOW - timedelta(minutes=80))['reasons']


@pytest.mark.parametrize(('field', 'value', 'reason'), [
    ('live_conns', 23, 'kpl_conns_low'),
    ('unicorn_heap_delta_bytes', 1, 'unicorn_heap_leak'),
    ('rss_mb', 156, 'feeder_rss_high'),
    ('updated_at', (NOW - timedelta(seconds=61)).isoformat(), 'feeder_status_stale'),
])
def test_feeder_faults(probe, field, value, reason):
    result = probe[0](feeder={field: value})
    assert result['status'] == 'degraded' and reason in result['reasons']


@pytest.mark.parametrize('hour,minute', [(8, 35), (12, 0)])
def test_off_hours_still_checks_feeder(probe, hour, minute):
    now = NOW.replace(hour=hour, minute=minute)
    result = probe[0](now=now, runtime=now - timedelta(hours=2), count=0, feeder={'status': 'stopped'})
    assert not result['in_live_window'] and result['status'] == 'degraded'
    assert 'wall_lag_exceeded' not in result['reasons'] and 'q2_active_low' not in result['reasons']
    assert 'feeder_not_running' in result['reasons']


def test_startup_integration(tmp_path, monkeypatch):
    monkeypatch.setattr(feed_health, 'probe_market_feed', lambda date, **kw: {'status': 'ok', 'path': kw['registry_path']})
    monkeypatch.setattr(startup, '_timed_probe', lambda *a, **kw: {})
    result = startup._health_probes(tmp_path, trade_date='2026-12-10', auto_heal=False)
    assert result['market_feed'] == {'status': 'ok', 'path': tmp_path / 'tickd_source_registry.jsonl'}
    assert 'market_feed' not in startup._health_probes(Path('.'))
