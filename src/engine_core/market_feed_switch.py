"""Declarative tickd market feed selection, provenance and contract audit."""
from __future__ import annotations

import argparse
from datetime import datetime, time as daytime
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
import time
from typing import Any, Mapping
from zoneinfo import ZoneInfo

from .tickd_source_meta import normalize_trade_date, record_source_provenance

TZ = ZoneInfo('Asia/Shanghai')
SOURCE_SPECS = {
    'kpl': {'wire_source': 'kpl_unix', 'env_profile': 'source.kpl.env', 'requires_feeder_service': True,
            'capabilities': {'vol_mode': 'cumulative_lots', 'vol_provenance': 'focus_2005_raw_else_vwap_accum',
                'amt_mode': 'cumulative_yuan', 'flow_mode': 'tickd_derived_delta',
                'orderbook_coverage': 'focus_144_plus_zt_b1a_else_zero', 'auction_rest_coverage': 'focus_144_only_else_zero',
                'kpl_native_factors': True, 'st_and_ipo_flags': 'stock_static_exact'}},
    'rabbitmq': {'wire_source': 'rabbitmq', 'env_profile': 'source.rabbitmq.env', 'requires_feeder_service': False,
            'capabilities': {'vol_mode': 'cumulative_lots', 'vol_provenance': 'exchange_raw',
                'amt_mode': 'cumulative_yuan', 'flow_mode': 'tickd_derived_delta',
                'orderbook_coverage': 'full_5level', 'auction_rest_coverage': 'full_5level',
                'kpl_native_factors': False, 'st_and_ipo_flags': 'code_prefix_inferred'}},
}


def _clock(now=None):
    now = now or datetime.now(TZ)
    return now.replace(tzinfo=TZ) if now.tzinfo is None else now.astimezone(TZ)


def default_config_path(core_data_root=None) -> Path:
    return Path(core_data_root or os.environ.get('CORE_DATA_ROOT') or Path.home() / 'core-data') / 'market_feed.json'


def build_config_document(active_source: str) -> dict[str, Any]:
    if active_source not in SOURCE_SPECS:
        raise ValueError('unknown source')
    return {'schema_version': 1, 'active_source': active_source,
            'sources': {name: {'enabled': name == active_source, **spec, 'capabilities': dict(spec['capabilities'])}
                        for name, spec in SOURCE_SPECS.items()}}


def validate_market_feed_config(doc: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(doc, Mapping) or type(doc.get('schema_version')) is not int or doc['schema_version'] != 1:
        raise ValueError('invalid schema_version')
    active = doc.get('active_source')
    if not isinstance(active, str) or active not in SOURCE_SPECS:
        raise ValueError('unknown active_source')
    sources = doc.get('sources')
    if not isinstance(sources, Mapping) or set(sources) != set(SOURCE_SPECS):
        raise ValueError('invalid sources')
    for name, source in sources.items():
        if not isinstance(source, Mapping) or type(source.get('enabled')) is not bool or source['enabled'] != (name == active):
            raise ValueError('sources must be mutually exclusive')
        for key, value in SOURCE_SPECS[name].items():
            if key in source and source[key] != value:
                raise ValueError(f'invalid {name} {key}')
    return dict(doc)


def load_market_feed_config(config_path=None) -> dict[str, Any] | None:
    path = Path(config_path) if config_path is not None else default_config_path()
    try:
        with path.open(encoding='utf-8') as f:
            doc = json.load(f)
    except FileNotFoundError:
        return None
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError('invalid market feed config') from exc
    return validate_market_feed_config(doc)


def save_market_feed_config(active_source: str, *, config_path=None) -> Path:
    doc = validate_market_feed_config(build_config_document(active_source))
    path = Path(config_path) if config_path is not None else default_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as f:
            name = f.name
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
        name = None
    finally:
        if name is not None:
            os.unlink(name)
    return path


def resolve_active_source(*, config_path=None, source_env_path=None) -> str:
    doc = load_market_feed_config(config_path)
    if doc is not None:
        return doc['active_source']
    path = Path(source_env_path or os.environ.get('TICKD_SOURCE_ENV') or Path.home() / 'tickdwork/source.env')
    if path.is_symlink():
        name = path.resolve().name
        for source, spec in SOURCE_SPECS.items():
            if name.endswith(spec['env_profile']):
                return source
    return 'uninitialized'


def build_source_metadata(source_name: str, *, trade_date=None, midday_switched=False, now=None) -> dict[str, Any]:
    if source_name not in SOURCE_SPECS:
        raise ValueError('unknown source')
    clock = _clock(now)
    return {'trade_date': normalize_trade_date(trade_date or clock.strftime('%Y%m%d')),
            'active_source': SOURCE_SPECS[source_name]['wire_source'], 'switched_at': clock.isoformat(timespec='seconds'),
            'midday_switched': midday_switched, 'capabilities': dict(SOURCE_SPECS[source_name]['capabilities'])}


def _redis():
    import redis
    return redis.Redis.from_url(os.environ.get('REDIS_URL') or 'redis://127.0.0.1:6379', decode_responses=True, socket_timeout=2, socket_connect_timeout=2)


def write_source_metadata(source_name: str, *, trade_date=None, midday_switched=False, now=None,
                          registry_path=None, audit_log_path=None, redis_client=None) -> dict[str, Any]:
    meta = build_source_metadata(source_name, trade_date=trade_date, midday_switched=midday_switched, now=now)
    record_source_provenance(meta, registry_path=registry_path)
    payload = json.dumps(meta, ensure_ascii=False, separators=(',', ':'))
    if audit_log_path is not None:
        with Path(audit_log_path).open('a', encoding='utf-8') as f:
            f.write(payload + '\n')
    client = redis_client if redis_client is not None else _redis()
    try:
        for key in (f"core:meta:tickd_source:{meta['trade_date']}", 'core:meta:tickd_source:latest'):
            client.set(key, payload, ex=7 * 86400)
    finally:
        if redis_client is None:
            client.close()
    return meta


def check_window_guard(*, now=None, force_midday=False) -> None:
    if daytime(9, 15) <= _clock(now).time().replace(tzinfo=None) <= daytime(9, 46, 30) and not force_midday:
        raise RuntimeError('switch blocked during 09:15–09:46:30; use --force-midday for emergency failover')


def verify_contract(source_name: str, *, now=None, redis_client=None, feeder_status_path=None) -> dict[str, Any]:
    clock = _clock(now)
    today = clock.strftime('%Y%m%d')
    hms = clock.time().replace(tzinfo=None)
    trading = daytime(9, 15) <= hms <= daytime(11, 30) or daytime(13) <= hms <= daytime(15)
    client = redis_client if redis_client is not None else _redis()
    try:
        active = set(client.smembers(f'q2:active:{today}'))
        bjs = [c for c in active if c.startswith(('92', '8', '4'))]
        rt = client.hgetall(f'm2:runtime:{today}')
        meta = client.get(f'core:meta:tickd_source:{today}')
        now_ms = int(clock.timestamp() * 1000)
        rt_ts = int(rt.get('ts') or 0)
        lag = round((now_ms - rt_ts) / 1000, 2) if rt_ts else -1
        pipe = client.pipeline(transaction=False)
        for c in sorted(active):
            pipe.hmget(f'q2:{c}', 'px', 'amt', 'vol', 'iv', 'ia', 'ln', 'ts')
        fresh = nonzero = 0
        ratios = []
        for px_s, amt_s, vol_s, iv_s, ia_s, ln_s, ts_s in pipe.execute():
            ts = int(ts_s or 0)
            fresh += ts > 0 and now_ms - ts <= 60000
            nonzero += int(iv_s or 0) > 0
            px, amt, vol = int(px_s or 0) / 1000, int(amt_s or 0), int(vol_s or 0)
            if amt >= 10000000 and vol > 0 and px > 0:
                ratios.append(amt / (vol * px))
        median = round(statistics.median(ratios), 2) if ratios else 0.0
        print(f'=== Post-Switch Contract Audit ({source_name}, {clock:%H:%M:%S}) ===')
        print(f'  q2:active:{today}        = {len(active)} (bjs_92xxxx={len(bjs)})')
        print(f"  m2:runtime lag_s         = {lag}s (source_in={rt.get('source_in')}, source_rej={rt.get('source_rej')})")
        print(f'  q2 fresh <=60s           = {fresh}/{len(active)} (nonzero_iv_now={nonzero})')
        print(f'  vol unit check amt/(v*p) = median {median} (expected ~100.0 lots, samples={len(ratios)})')
        print(f'  source metadata          = {meta}')
        if source_name == 'kpl':
            path = Path(feeder_status_path or Path.home() / 'tickdwork/kpl_feeder/status.json')
            if path.exists():
                st = json.loads(path.read_text())
                print(f"  kpl-feeder               = status:{st.get('status')} conns:{st.get('live_conns')} rss:{st.get('rss_mb')}MB unicorn_leak:{st.get('unicorn_heap_delta_bytes')}B batches:{st.get('tickd_sink', {}).get('batches_emitted')}")
        if bjs or (trading and (len(active) < 5000 or fresh < 4500 or (ratios and not 85 <= median <= 115))):
            raise RuntimeError('contract audit failed')
        print('CONTRACT_AUDIT_PASS')
        return {'active_count': len(active), 'bjs_count': len(bjs), 'lag_s': lag, 'fresh_60s': fresh, 'median_ratio': median}
    finally:
        if redis_client is None:
            client.close()


def apply_source_switch(target: str, *, force_midday=False, seed_checkpoint='', config_path=None, work_dir=None,
                        registry_path=None, dry_run=False, run_cmd=subprocess.run, sleep_fn=time.sleep, now=None) -> dict[str, Any]:
    if target not in SOURCE_SPECS:
        raise ValueError('unknown source')
    clock = _clock(now)
    check_window_guard(now=clock, force_midday=force_midday)
    work = Path(work_dir or Path.home() / 'tickdwork')
    env = work / SOURCE_SPECS[target]['env_profile']
    if not env.is_file():
        raise FileNotFoundError(env)
    plan = {'target': target, 'config_path': str(config_path or default_config_path()), 'source_env': str(env), 'dry_run': dry_run}
    if dry_run:
        return plan
    if target == 'kpl':
        (work / 'kpl_feeder').mkdir(parents=True, exist_ok=True)
        (work / 'logs').mkdir(parents=True, exist_ok=True)
        checkpoint = work / 'kpl_feeder' / f'intraday_state_{clock:%Y%m%d}.json.gz'
        if seed_checkpoint and Path(seed_checkpoint).is_file() and not checkpoint.exists():
            shutil.copyfile(seed_checkpoint, checkpoint)
    else:
        for action in ('stop', 'disable'):
            run_cmd(['sudo', 'systemctl', action, 'kpl-feeder.service'], check=False)
    save_market_feed_config(target, config_path=config_path)
    # A temporary symlink in the same directory makes replacement atomic.
    fd, name = tempfile.mkstemp(prefix='.source.env.', dir=work)
    os.close(fd)
    os.unlink(name)
    try:
        os.symlink(str(env.absolute()), name)
        os.replace(name, work / 'source.env')
    finally:
        if os.path.lexists(name):
            os.unlink(name)
    run_cmd(['sudo', 'systemctl', 'restart', 'tickd.service'], check=True)
    if target == 'kpl':
        sock = work / 'tickd_feed.sock'
        for _ in range(40):
            if sock.is_socket():
                break
            sleep_fn(.1)
        if not sock.is_socket():
            raise RuntimeError(f'tickd did not bind {sock}')
        for action in ('enable', 'restart'):
            run_cmd(['sudo', 'systemctl', action, 'kpl-feeder.service'], check=True)
    midday = daytime(9, 25) <= clock.time().replace(tzinfo=None) <= daytime(15, 5)
    write_source_metadata(target, now=clock, midday_switched=midday, registry_path=registry_path, audit_log_path=work / 'source_switch_audit.jsonl')
    sleep_fn(16 if target == 'kpl' else 5)
    run_cmd(['systemctl', 'is-active', 'tickd.service'] + (['kpl-feeder.service'] if target == 'kpl' else []), check=True)
    verify_contract(target, now=now, feeder_status_path=work / 'kpl_feeder/status.json')
    return plan


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', nargs='?', choices=(*SOURCE_SPECS, 'status'), default='status')
    parser.add_argument('--force-midday', action='store_true')
    parser.add_argument('--seed-checkpoint', default='')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--config')
    parser.add_argument('--work-dir')
    args = parser.parse_args(argv)
    try:
        if args.action == 'status':
            config = Path(args.config) if args.config else default_config_path()
            work = Path(args.work_dir or Path.home() / 'tickdwork')
            doc = load_market_feed_config(config)
            source = resolve_active_source(config_path=config, source_env_path=work / 'source.env')
            print(f'config_path    : {config}')
            print(f"active_profile : {source} ({'market_feed.json' if doc is not None else 'source.env'})")
            print(f'tickd_binary   : {Path("/home/exedev/services/tickd/current").resolve()}')
            for service in ('tickd.service', 'kpl-feeder.service'):
                print(f'{service}:', end=' ', flush=True)
                subprocess.run(['systemctl', 'is-active', service], check=False)
            verify_contract(source, feeder_status_path=work / 'kpl_feeder/status.json')
        else:
            print(json.dumps(apply_source_switch(args.action, force_midday=args.force_midday, seed_checkpoint=args.seed_checkpoint,
                config_path=args.config, work_dir=args.work_dir, dry_run=args.dry_run), ensure_ascii=False))
        return 0
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print(f'[ERR] {exc}', file=__import__('sys').stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
