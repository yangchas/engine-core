"""Read-only market feed health snapshot."""
from __future__ import annotations

import argparse
from datetime import date, datetime, time
import json
import math
import logging
import signal
import sys
import time as time_module
import os
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ..tickd_source_meta import get_trade_date_source, normalize_trade_date, record_source_provenance
from .. import market_feed_switch

_TZ = ZoneInfo('Asia/Shanghai')


def _number(value: Any) -> float | None:
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _timestamp(value: Any) -> datetime | None:
    number = _number(value)
    try:
        if number is not None:
            if abs(number) >= 100_000_000_000:
                number /= 1000
            return datetime.fromtimestamp(number, _TZ)
        if isinstance(value, str):
            result = datetime.fromisoformat(value.replace('Z', '+00:00'))
            return result.replace(tzinfo=_TZ) if result.tzinfo is None else result.astimezone(_TZ)
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _is_trading_day(day_iso: str) -> bool:
    root = Path(os.environ.get('CORE_DATA_ROOT') or Path.home() / 'core-data')
    try:
        path = root / 'trade_dates.json'
        if path.exists():
            values = json.loads(path.read_text(encoding='utf-8'))
        else:
            calendar = json.loads((root / 'trade_calendar/calendar.json').read_text(encoding='utf-8'))
            values = [row['d'] for row in calendar['days'] if row.get('t') == 1]
        dates = {date.fromisoformat(value).isoformat() for value in values}
    except (OSError, ValueError, TypeError, KeyError):
        dates = set()
    return day_iso in dates if dates and min(dates) <= day_iso <= max(dates) else date.fromisoformat(day_iso).weekday() < 5


def probe_market_feed(trade_date: str, *, now: datetime | None = None, redis_client: Any = None,
                      registry_path: str | Path | None = None, feeder_status_path: str | Path | None = None,
                      max_lag_seconds: float = 30.0, min_active_symbols: int = 5000,
                      min_kpl_conns: int = 24, max_kpl_rss_mb: float = 155.0,
                      max_feeder_status_age_seconds: float = 60.0) -> dict[str, Any]:
    ymd = normalize_trade_date(trade_date)
    clock = now or datetime.now(_TZ)
    clock = clock.replace(tzinfo=_TZ) if clock.tzinfo is None else clock.astimezone(_TZ)
    hms = clock.time().replace(tzinfo=None)
    in_connect_window = clock.strftime('%Y%m%d') == ymd and _is_trading_day(clock.date().isoformat()) and time(9, 4) <= hms.replace(microsecond=0) <= time(15, 10)
    live = clock.strftime('%Y%m%d') == ymd and (time(9, 16) <= hms <= time(11, 30) or time(13, 1) <= hms <= time(15))
    result: dict[str, Any] = {'status': 'ok', 'trade_date': ymd, 'active_source': None,
        'orderbook_coverage': None, 'in_live_window': live, 'q2_active_count': None,
        'wall_lag_seconds': None, 'feeder': None, 'reasons': []}
    client = redis_client
    owned = client is None
    try:
        if owned:
            import redis
            client = redis.Redis.from_url(os.environ.get('REDIS_URL') or 'redis://127.0.0.1:6379',
                decode_responses=True, socket_timeout=2, socket_connect_timeout=2)
        try:
            meta = get_trade_date_source(ymd, registry_path=registry_path, redis_client=client)
            ts, source_in, source_rej = client.hmget(f'm2:runtime:{ymd}', 'ts', 'source_in', 'source_rej')
            count = client.scard(f'q2:active:{ymd}')
        except Exception:
            result.update(status='degraded', reasons=['redis_unavailable'])
            return result
        result['active_source'] = (meta or {}).get('active_source')
        result['orderbook_coverage'] = ((meta or {}).get('capabilities') or {}).get('orderbook_coverage')
        result['q2_active_count'] = count
        result['source_in'], result['source_rej'] = source_in, source_rej
        stamp = _timestamp(ts)
        if stamp is not None:
            result['wall_lag_seconds'] = (clock - stamp).total_seconds()
        reasons = result['reasons']
        if result['active_source'] == 'kpl_unix':
            path = Path(feeder_status_path or os.environ.get('KPL_FEEDER_STATUS_PATH') or Path.home() / 'tickdwork/kpl_feeder/status.json')
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
                if not isinstance(data, dict):
                    raise ValueError('invalid status')
                conn_parts = str(data.get('live_conns', '')).split('/')
                conns = _number(conn_parts[0])
                expected_conns = _number(conn_parts[1]) if len(conn_parts) == 2 else None
                rss = _number(data.get('rss_mb'))
                heap = _number(data.get('unicorn_heap_delta_bytes'))
                updated_raw = data.get('updated_at') or data.get('now')
                updated = _timestamp(updated_raw) if updated_raw is not None else datetime.fromtimestamp(path.stat().st_mtime, _TZ)
                age = (clock - updated).total_seconds() if updated is not None else None
                result['feeder'] = {'status': data.get('status'), 'live_conns': int(conns) if conns is not None else None,
                    'expected_conns': int(expected_conns) if expected_conns is not None else None,
                    'rss_mb': rss, 'unicorn_heap_delta_bytes': heap, 'updated_at': updated_raw, 'status_age_seconds': age}
                legitimate_sleep = not in_connect_window and data.get('status') == 'sleeping'
                if data.get('status') != 'running' and not legitimate_sleep: reasons.append('feeder_not_running')
                if not legitimate_sleep and (conns is None or conns < min_kpl_conns or (expected_conns is not None and expected_conns > 0 and conns < expected_conns)): reasons.append('kpl_conns_low')
                if heap is None or heap > 0: reasons.append('unicorn_heap_leak')
                if rss is None or rss > max_kpl_rss_mb: reasons.append('feeder_rss_high')
                if age is None or age > max_feeder_status_age_seconds: reasons.append('feeder_status_stale')
            except (OSError, ValueError, TypeError, OverflowError):
                reasons.append('feeder_status_unavailable')
        if live:
            if count < min_active_symbols: reasons.append('q2_active_low')
            if stamp is None: reasons.append('runtime_ts_missing')
            elif result['wall_lag_seconds'] > max_lag_seconds: reasons.append('wall_lag_exceeded')
        elif result['active_source'] is None:
            reasons.append('source_meta_unset')
        if reasons and reasons != ['source_meta_unset']:
            result['status'] = 'degraded'
        return result
    finally:
        if owned and client is not None:
            client.close()


def detect_active_tickd_profile(source_env_path: str | Path | None = None, *, config_path: str | Path | None = None) -> str:
    return market_feed_switch.resolve_active_source(config_path=config_path, source_env_path=source_env_path)


def _contract(status: str, detail: dict[str, Any], error_code: str = '', retryable: bool = False) -> dict[str, Any]:
    return {'contract': 1, 'status': status, 'error_code': error_code,
            'retryable': retryable, 'artifacts': [], 'detail': detail}


def _read_status(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def reload_kpl_feeder(trade_date: str, *, source_env_path=None, feeder_status_path=None,
                      registry_path=None, redis_client=None, timeout_seconds: float = 35.0,
                      poll_interval: float = 0.5, min_kpl_conns: int = 24, min_universe: int = 5000,
                      kill_fn=os.kill, sleep_fn=time_module.sleep, now_fn=lambda: datetime.now(_TZ)) -> tuple[int, dict[str, Any]]:
    ymd = normalize_trade_date(trade_date)
    profile = detect_active_tickd_profile(source_env_path)
    if profile != 'kpl':
        return 0, _contract('ok', {'skipped': 'active_source_not_kpl', 'profile': profile, 'trade_date': ymd})
    path = Path(feeder_status_path or os.environ.get('KPL_FEEDER_STATUS_PATH') or Path.home() / 'tickdwork/kpl_feeder/status.json')
    pid = _read_status(path).get('pid')
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return 75, _contract('failed', {'trade_date': ymd}, 'KPL_FEEDER_NOT_RUNNING', True)
    try:
        kill_fn(pid, signal.SIGHUP)
    except ProcessLookupError:
        return 75, _contract('failed', {'old_pid': pid, 'trade_date': ymd}, 'KPL_FEEDER_NOT_RUNNING', True)
    deadline = time_module.monotonic() + max(0, timeout_seconds)
    while time_module.monotonic() < deadline:
        data = _read_status(path)
        new_pid = data.get('pid')
        conns = _number(str(data.get('live_conns', '')).split('/')[0])
        universe = _number(data.get('universe_total_sh_sz'))
        if (isinstance(new_pid, int) and not isinstance(new_pid, bool) and new_pid > 0 and new_pid != pid
                and data.get('status') == 'running' and data.get('today') == ymd
                and conns is not None and conns >= min_kpl_conns and universe is not None and universe >= min_universe):
            clock = now_fn()
            clock = clock.replace(tzinfo=_TZ) if clock.tzinfo is None else clock.astimezone(_TZ)
            meta = market_feed_switch.build_source_metadata('kpl', trade_date=ymd, now=clock)
            record_source_provenance(meta, registry_path=registry_path)
            client = redis_client
            try:
                if client is None:
                    import redis
                    client = redis.Redis.from_url(os.environ.get('REDIS_URL') or 'redis://127.0.0.1:6379', decode_responses=True, socket_timeout=2, socket_connect_timeout=2)
                payload = json.dumps(meta, ensure_ascii=False, separators=(',', ':'))
                for key in (f'core:meta:tickd_source:{ymd}', 'core:meta:tickd_source:latest'):
                    client.set(key, payload, ex=7 * 86400)
            except Exception:
                logging.getLogger(__name__).warning('Failed to write tickd source metadata to Redis', exc_info=True)
            finally:
                if redis_client is None and client is not None:
                    try:
                        client.close()
                    except Exception:
                        logging.getLogger(__name__).warning('Failed to close Redis client', exc_info=True)
            return 0, _contract('ok', {'old_pid': pid, 'new_pid': new_pid, 'trade_date': ymd,
                'live_conns': int(conns), 'universe_total_sh_sz': int(universe), 'rss_mb': data.get('rss_mb')})
        sleep_fn(min(max(0, poll_interval), max(0, deadline - time_module.monotonic())))
    return 75, _contract('failed', {'old_pid': pid, 'trade_date': ymd}, 'KPL_FEEDER_RELOAD_TIMEOUT', True)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == 'guardian-run':
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--mode', choices=('reload-kpl', 'health-check'), required=True)
        parser.add_argument('--date')
        args = parser.parse_args(argv[1:])
        trade_date = args.date
        if not trade_date:
            try:
                incoming = json.load(sys.stdin)
                trade_date = incoming.get('trade_date') if isinstance(incoming, dict) else None
            except (ValueError, OSError):
                pass
        trade_date = trade_date or datetime.now(_TZ).strftime('%Y-%m-%d')
        if args.mode == 'reload-kpl':
            rc, result = reload_kpl_feeder(trade_date)
        else:
            detail = probe_market_feed(trade_date)
            if detail['status'] == 'ok':
                rc, result = 0, _contract('ok', detail)
            else:
                live = detail['in_live_window']
                rc, result = (75 if live else 10), _contract('failed' if live else 'degraded', detail, 'MARKET_FEED_DEGRADED', live)
        print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
        return rc
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', default=datetime.now(_TZ).strftime('%Y-%m-%d'))
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    result = probe_market_feed(args.date)
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':') if args.json else None, indent=None if args.json else 2))
    return 0 if result['status'] == 'ok' else 10


if __name__ == '__main__':
    raise SystemExit(main())
