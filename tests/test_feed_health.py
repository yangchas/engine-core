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


def test_status_now_fallback(probe):
    timestamp = (NOW - timedelta(seconds=12)).isoformat()
    result = probe[0](feeder={'updated_at': None, 'now': timestamp})
    assert result['feeder']['updated_at'] == timestamp
    assert result['feeder']['status_age_seconds'] == 12


def test_dynamic_connection_count(probe):
    run, _ = probe
    assert run(feeder={'live_conns': '30/30'})['status'] == 'ok'
    assert 'kpl_conns_low' in run(feeder={'live_conns': '29/30'})['reasons']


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


@pytest.mark.filterwarnings("error::DeprecationWarning")
def test_reload_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("CORE_DATA_ROOT", str(tmp_path))
    import signal
    link = tmp_path / 'source.env'
    link.symlink_to('source.rabbitmq.env')
    rc, result = feed_health.reload_kpl_feeder('2026-12-10', source_env_path=link)
    assert rc == 0 and result['detail']['skipped'] == 'active_source_not_kpl'
    link.unlink()
    link.symlink_to('source.kpl.env')
    status = tmp_path / 'status.json'
    registry = tmp_path / 'registry.jsonl'
    status.write_text(json.dumps({'pid': 123, 'status': 'running'}))
    writes = {}
    class RedisWrite:
        def set(self, key, value, *, ex): writes[key] = (ex, json.loads(value))
    def kill(pid, sig):
        assert (pid, sig) == (123, signal.SIGHUP)
        status.write_text(json.dumps({'pid': 124, 'status': 'running', 'today': '20261210', 'live_conns': '24/24', 'universe_total_sh_sz': 5100, 'rss_mb': 80}))
    rc, result = feed_health.reload_kpl_feeder('2026-12-10', source_env_path=link, feeder_status_path=status, registry_path=registry, redis_client=RedisWrite(), kill_fn=kill)
    assert rc == 0 and result['detail']['new_pid'] == 124
    meta = json.loads(registry.read_text())
    assert meta['trade_date'] == '20261210' and meta['active_source'] == 'kpl_unix'
    assert writes['core:meta:tickd_source:20261210'] == (604800, meta)
    assert writes['core:meta:tickd_source:latest'] == (604800, meta)
    status.write_text(json.dumps({'pid': 123}))
    def missing(*args): raise ProcessLookupError()
    rc, result = feed_health.reload_kpl_feeder('20261210', source_env_path=link, feeder_status_path=status, kill_fn=missing)
    assert rc == 75 and result['error_code'] == 'KPL_FEEDER_NOT_RUNNING' and result['retryable']
    rc, result = feed_health.reload_kpl_feeder('20261210', source_env_path=link, feeder_status_path=status, kill_fn=lambda *a: None, timeout_seconds=0)
    assert rc == 75 and result['error_code'] == 'KPL_FEEDER_RELOAD_TIMEOUT' and result['retryable']


def test_guardian_contract(monkeypatch, capsys):
    import io
    import sys
    monkeypatch.setattr(sys, 'stdin', io.StringIO('{"trade_date":"2026-12-10"}'))
    monkeypatch.setattr(feed_health, 'probe_market_feed', lambda date: {'status': 'ok', 'trade_date': date, 'in_live_window': True})
    assert feed_health.main(['guardian-run', '--mode', 'health-check']) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['contract'] == 1 and result['detail']['trade_date'] == '2026-12-10'
    monkeypatch.setattr(sys, 'stdin', io.StringIO('{"trade_date":"2026-12-10"}'))
    monkeypatch.setattr(feed_health, 'reload_kpl_feeder', lambda date: (0, {'contract': 1, 'date': date}))
    assert feed_health.main(['guardian-run', '--mode', 'reload-kpl']) == 0
    assert json.loads(capsys.readouterr().out) == {'contract': 1, 'date': '2026-12-10'}


@pytest.mark.parametrize(('live', 'rc', 'status', 'retryable'), [(True, 75, 'failed', True), (False, 10, 'degraded', False)])
def test_guardian_degraded(monkeypatch, capsys, live, rc, status, retryable):
    monkeypatch.setattr(feed_health, 'probe_market_feed', lambda date: {'status': 'degraded', 'in_live_window': live})
    assert feed_health.main(['guardian-run', '--mode', 'health-check', '--date', '2026-12-10']) == rc
    result = json.loads(capsys.readouterr().out)
    assert (result['status'], result['error_code'], result['retryable']) == (status, 'MARKET_FEED_DEGRADED', retryable)


def test_detect_profile_prefers_config(tmp_path):
    from engine_core import market_feed_switch
    link = tmp_path / 'source.env'
    link.symlink_to('source.rabbitmq.env')
    config = tmp_path / 'market_feed.json'
    market_feed_switch.save_market_feed_config('kpl', config_path=config)
    assert feed_health.detect_active_tickd_profile(link, config_path=config) == 'kpl'
    config.write_text('{')
    with pytest.raises(ValueError):
        feed_health.detect_active_tickd_profile(link, config_path=config)

@pytest.mark.parametrize('now', [NOW.replace(hour=20, minute=55), NOW.replace(hour=8, minute=35), NOW.replace(day=12)])
def test_sleeping_outside_window(probe, now):
    result = probe[0](now=now, feeder={'status': 'sleeping', 'live_conns': '0/35'})
    assert result['status'] == 'ok'

@pytest.mark.parametrize('hour', [9, 12])
def test_sleeping_inside_window(probe, hour):
    result = probe[0](now=NOW.replace(hour=hour, minute=10), feeder={'status': 'sleeping', 'live_conns': '0/35'})
    assert result['status'] == 'degraded'
    assert {'feeder_not_running', 'kpl_conns_low'} <= set(result['reasons'])

@pytest.mark.parametrize(('field', 'value', 'reason'), [
    ('unicorn_heap_delta_bytes', 1, 'unicorn_heap_leak'),
    ('rss_mb', 156, 'feeder_rss_high'),
    ('updated_at', (NOW.replace(hour=20) - timedelta(seconds=61)).isoformat(), 'feeder_status_stale'),
])
def test_sleeping_still_checks_health(probe, field, value, reason):
    result = probe[0](now=NOW.replace(hour=20), feeder={'status': 'sleeping', 'live_conns': '0/35', field: value})
    assert result['status'] == 'degraded' and reason in result['reasons']
