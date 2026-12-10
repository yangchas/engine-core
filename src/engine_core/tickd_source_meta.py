"""Durable per-day tickd source provenance."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
from typing import Any, Mapping


def default_registry_path(core_data_root: str | Path | None = None) -> Path:
    return Path(core_data_root or os.environ.get('CORE_DATA_ROOT') or Path.home() / 'core-data') / 'tickd_source_registry.jsonl'


def normalize_trade_date(trade_date: str) -> str:
    if not isinstance(trade_date, str) or len(trade_date) not in (8, 10):
        raise ValueError('invalid trade_date')
    fmt = '%Y%m%d' if len(trade_date) == 8 else '%Y-%m-%d'
    try:
        date = datetime.strptime(trade_date, fmt)
        if date.strftime(fmt) != trade_date:
            raise ValueError('invalid trade_date')
        return date.strftime('%Y%m%d')
    except ValueError as exc:
        raise ValueError('invalid trade_date') from exc


def record_source_provenance(meta: Mapping[str, Any], *, registry_path: str | Path | None = None) -> Path:
    entry = dict(meta)
    entry['trade_date'] = normalize_trade_date(entry.get('trade_date'))
    if not isinstance(entry.get('active_source'), str) or not entry['active_source'].strip():
        raise ValueError('invalid active_source')
    payload = json.dumps(entry, ensure_ascii=False, separators=(',', ':')) + '\n'
    path = Path(registry_path) if registry_path is not None else default_registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    return path


def get_trade_date_source(trade_date: str, *, registry_path: str | Path | None = None, redis_client: Any = None) -> dict[str, Any] | None:
    day = normalize_trade_date(trade_date)
    path = Path(registry_path) if registry_path is not None else default_registry_path()
    result = None
    try:
        with path.open(encoding='utf-8') as f:
            for line in f:
                entry = json.loads(line)
                if normalize_trade_date(entry['trade_date']) == day:
                    result = entry
    except FileNotFoundError:
        pass
    if result is None and redis_client is not None:
        payload = redis_client.get(f'core:meta:tickd_source:{day}')
        if payload:
            result = json.loads(payload)
    return result


def has_full_5level_orderbook(trade_date: str, *, registry_path: str | Path | None = None, redis_client: Any = None) -> bool | None:
    entry = get_trade_date_source(trade_date, registry_path=registry_path, redis_client=redis_client)
    return None if entry is None else (entry.get('capabilities') or {}).get('orderbook_coverage') == 'full_5level'
