"""Read-only market feed health snapshot."""
from __future__ import annotations

import argparse
from datetime import datetime, time
import json
import math
import os
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ..tickd_source_meta import get_trade_date_source, normalize_trade_date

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


def probe_market_feed(trade_date: str, *, now: datetime | None = None, redis_client: Any = None,
                      registry_path: str | Path | None = None, feeder_status_path: str | Path | None = None,
                      max_lag_seconds: float = 30.0, min_active_symbols: int = 5000,
                      min_kpl_conns: int = 24, max_kpl_rss_mb: float = 155.0,
                      max_feeder_status_age_seconds: float = 60.0) -> dict[str, Any]:
    ymd = normalize_trade_date(trade_date)
    clock = now or datetime.now(_TZ)
    clock = clock.replace(tzinfo=_TZ) if clock.tzinfo is None else clock.astimezone(_TZ)
    hms = clock.time().replace(tzinfo=None)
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
                conns = _number(str(data.get('live_conns', '')).split('/')[0])
                rss = _number(data.get('rss_mb'))
                heap = _number(data.get('unicorn_heap_delta_bytes'))
                updated = _timestamp(data.get('updated_at')) if data.get('updated_at') is not None else datetime.fromtimestamp(path.stat().st_mtime, _TZ)
                age = (clock - updated).total_seconds() if updated is not None else None
                result['feeder'] = {'status': data.get('status'), 'live_conns': int(conns) if conns is not None else None,
                    'rss_mb': rss, 'unicorn_heap_delta_bytes': heap, 'updated_at': data.get('updated_at'), 'status_age_seconds': age}
                if data.get('status') != 'running': reasons.append('feeder_not_running')
                if conns is None or conns < min_kpl_conns: reasons.append('kpl_conns_low')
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', default=datetime.now(_TZ).strftime('%Y-%m-%d'))
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    result = probe_market_feed(args.date)
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':') if args.json else None, indent=None if args.json else 2))
    return 0 if result['status'] == 'ok' else 10


if __name__ == '__main__':
    raise SystemExit(main())
