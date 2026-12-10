import pytest


def test_config_rejects_both_enabled():
    from engine_core.market_feed_switch import build_config_document, validate_market_feed_config
    doc = build_config_document('kpl')
    doc['sources']['rabbitmq']['enabled'] = True
    with pytest.raises(ValueError):
        validate_market_feed_config(doc)

import json
import socket
from datetime import datetime
from pathlib import Path

from engine_core import market_feed_switch as switch


@pytest.mark.parametrize('source', ['kpl', 'rabbitmq'])
def test_config_matrix(source):
    doc = switch.build_config_document(source)
    assert switch.validate_market_feed_config(doc) == doc
    assert doc['sources'][source]['enabled'] is True
    other = 'rabbitmq' if source == 'kpl' else 'kpl'
    assert doc['sources'][other]['enabled'] is False
    doc['sources'][source]['enabled'] = False
    with pytest.raises(ValueError):
        switch.validate_market_feed_config(doc)
    doc['sources'][other]['enabled'] = True
    with pytest.raises(ValueError):
        switch.validate_market_feed_config(doc)


def test_invalid_sources():
    with pytest.raises(ValueError):
        switch.build_config_document('unknown')
    for mutate in (lambda d: d.update(active_source='unknown'),
                   lambda d: d['sources'].update(unknown={'enabled': False}),
                   lambda d: d['sources'].pop('rabbitmq'),
                   lambda d: d['sources']['kpl'].update(enabled=1)):
        doc = switch.build_config_document('kpl')
        mutate(doc)
        with pytest.raises(ValueError):
            switch.validate_market_feed_config(doc)


def test_resolution_and_atomic_save(tmp_path):
    config = tmp_path / 'market_feed.json'
    link = tmp_path / 'source.env'
    link.symlink_to('source.rabbitmq.env')
    assert switch.resolve_active_source(config_path=config, source_env_path=link) == 'rabbitmq'
    switch.save_market_feed_config('kpl', config_path=config)
    assert switch.resolve_active_source(config_path=config, source_env_path=link) == 'kpl'
    config.write_text('{broken')
    with pytest.raises(ValueError):
        switch.resolve_active_source(config_path=config, source_env_path=link)
    link.unlink()
    config.unlink()
    assert switch.resolve_active_source(config_path=config, source_env_path=link) == 'uninitialized'


def test_window_guard():
    morning = datetime(2026, 12, 10, 9, 20)
    with pytest.raises(RuntimeError):
        switch.check_window_guard(now=morning)
    switch.check_window_guard(now=morning, force_midday=True)
    switch.check_window_guard(now=datetime(2026, 12, 10, 12))


@pytest.mark.parametrize('source,actions', [
    ('kpl', ['restart tickd.service', 'enable kpl-feeder.service', 'restart kpl-feeder.service']),
    ('rabbitmq', ['stop kpl-feeder.service', 'disable kpl-feeder.service', 'restart tickd.service']),
])
def test_switch(tmp_path, monkeypatch, source, actions):
    config = tmp_path / 'market_feed.json'
    registry = tmp_path / 'registry.jsonl'
    (tmp_path / f'source.{source}.env').write_text('')
    commands = []
    class Redis:
        def set(self, *args, **kwargs): pass
        def close(self): pass
    monkeypatch.setattr(switch, '_redis', Redis)
    audits = []
    monkeypatch.setattr(switch, 'verify_contract', lambda name, **kw: audits.append(name))
    sock = socket.socket(socket.AF_UNIX)
    sock.bind(str(tmp_path / 'tickd_feed.sock'))
    try:
        now = datetime(2026, 12, 10, 12)
        run = lambda args, **kwargs: commands.append(' '.join(args[-2:]))
        result = switch.apply_source_switch(source, now=now, config_path=config, work_dir=tmp_path,
                    registry_path=registry, run_cmd=run, sleep_fn=lambda _: None, dry_run=True)
        assert result['dry_run'] and not config.exists() and not commands
        switch.apply_source_switch(source, now=now, config_path=config, work_dir=tmp_path,
                    registry_path=registry, run_cmd=run, sleep_fn=lambda _: None)
        assert switch.load_market_feed_config(config)['active_source'] == source
        assert (tmp_path / 'source.env').resolve() == (tmp_path / f'source.{source}.env').resolve()
        assert json.loads(registry.read_text())['active_source'] == switch.SOURCE_SPECS[source]['wire_source']
        assert json.loads((tmp_path / 'source_switch_audit.jsonl').read_text())['trade_date'] == '20261210'
        assert commands[:len(actions)] == actions
        assert audits == [source]
    finally:
        sock.close()


def test_wrapper_is_thin():
    script = (Path(__file__).resolve().parents[1] / 'services/kpl_feeder/tickd-switch.sh').read_text()
    assert len(script.splitlines()) <= 15
    assert '-m engine_core.market_feed_switch' in script and '<<' not in script


def test_native_factor_capabilities():
    kpl = switch.SOURCE_SPECS['kpl']['capabilities']
    assert kpl['orderbook_coverage'] == 'focus_144_plus_zt_b1a_else_zero'
    assert kpl['auction_rest_coverage'] == 'focus_144_only_else_zero'
    assert kpl['kpl_native_factors'] is True
    assert switch.SOURCE_SPECS['rabbitmq']['capabilities']['kpl_native_factors'] is False
