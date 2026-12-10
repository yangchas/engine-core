"""Read KPL factor capabilities from live Q2 and archived PIT slices."""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import date, datetime
import gzip
import json
import os
from pathlib import Path
from typing import Any, Iterable, Mapping

KPL_FLAG_L2_FLOW = 1 << 0
KPL_FLAG_CHIP_MCAP = 1 << 1
KPL_FLAG_MOMENTUM = 1 << 2
KPL_FLAG_AUC_VR = 1 << 3
KPL_FLAG_ZT_BOARD = 1 << 4
KPL_FLAG_EXACT_5LEVEL = 1 << 5
KPL_FLAG_AUC_NET = 1 << 6
KPL_FLAG_AUC_AMT = 1 << 7
KPL_FLAG_KPL_AMT_2M = 1 << 8
Q2_KPL_FIELDS = ("mbuy", "msell", "mnet", "tr", "rmc", "avr", "kspd", "vr", "ztb", "kflg", "amnet", "aamt", "kamt2m")


@dataclass(frozen=True, slots=True)
class KplFactorSnapshot:
    symbol: str
    kpl_ext_flags: int
    main_buy_yuan: int | None
    main_sell_yuan: int | None
    main_net_yuan: int | None
    turn_real_pct: float | None
    real_mcap_yuan: int | None
    speed_pct: float | None
    vol_ratio: float | None
    auc_vr: float | None
    zt_board: int
    auction_net_yuan: int | None
    auc_amt_yuan: int | None
    kpl_amt_2m_yuan: int | None

    @property
    def has_l2_flow(self) -> bool: return bool(self.kpl_ext_flags & KPL_FLAG_L2_FLOW)
    @property
    def has_chip_mcap(self) -> bool: return bool(self.kpl_ext_flags & KPL_FLAG_CHIP_MCAP)
    @property
    def has_momentum(self) -> bool: return bool(self.kpl_ext_flags & KPL_FLAG_MOMENTUM)
    @property
    def has_auc_vr(self) -> bool: return bool(self.kpl_ext_flags & KPL_FLAG_AUC_VR)
    @property
    def has_zt_board(self) -> bool: return bool(self.kpl_ext_flags & KPL_FLAG_ZT_BOARD)
    @property
    def has_exact_5level_book(self) -> bool: return bool(self.kpl_ext_flags & KPL_FLAG_EXACT_5LEVEL)

    @property
    def has_auc_net(self) -> bool: return bool(self.kpl_ext_flags & KPL_FLAG_AUC_NET)
    @property
    def has_auc_amt(self) -> bool: return bool(self.kpl_ext_flags & KPL_FLAG_AUC_AMT)
    @property
    def has_kpl_amt_2m(self) -> bool: return bool(self.kpl_ext_flags & KPL_FLAG_KPL_AMT_2M)

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        for name in ('has_l2_flow', 'has_chip_mcap', 'has_momentum', 'has_auc_vr', 'has_zt_board', 'has_exact_5level_book', 'has_auc_net', 'has_auc_amt', 'has_kpl_amt_2m'):
            result[name] = getattr(self, name)
        return result


def _text(value: Any) -> str:
    return value.decode('utf-8') if isinstance(value, bytes) else str(value)


def parse_q2_kpl_factors(symbol: str, q2_hash: Mapping[str, Any]) -> KplFactorSnapshot | None:
    values = {_text(key): value for key, value in q2_hash.items()}
    flags = int(values.get('kflg') or 0)
    if not flags:
        return None

    def number(key: str, flag: int, scale: bool = False) -> int | float | None:
        value = values.get(key)
        if not flags & flag or value is None or value == '' or value == b'':
            return None
        parsed = int(value)
        return parsed / 100.0 if scale else parsed

    return KplFactorSnapshot(
        symbol=_text(symbol), kpl_ext_flags=flags,
        main_buy_yuan=number('mbuy', KPL_FLAG_L2_FLOW), main_sell_yuan=number('msell', KPL_FLAG_L2_FLOW),
        main_net_yuan=number('mnet', KPL_FLAG_L2_FLOW), turn_real_pct=number('tr', KPL_FLAG_CHIP_MCAP, True),
        real_mcap_yuan=number('rmc', KPL_FLAG_CHIP_MCAP), speed_pct=number('kspd', KPL_FLAG_MOMENTUM, True),
        vol_ratio=number('vr', KPL_FLAG_MOMENTUM, True), auc_vr=number('avr', KPL_FLAG_AUC_VR, True),
        zt_board=number('ztb', KPL_FLAG_ZT_BOARD) or 0,
        auction_net_yuan=number('amnet', KPL_FLAG_AUC_NET),
        auc_amt_yuan=number('aamt', KPL_FLAG_AUC_AMT),
        kpl_amt_2m_yuan=number('kamt2m', KPL_FLAG_KPL_AMT_2M),
    )


def _day(value: str) -> str:
    return datetime.strptime(value, '%Y-%m-%d' if '-' in value else '%Y%m%d').date().isoformat()


def fetch_live_kpl_factors(symbols: Iterable[str] | None = None, *, trade_date: str | None = None,
                           redis_client: Any = None, q2_prefix: str = 'q2:') -> dict[str, KplFactorSnapshot]:
    owned = redis_client is None
    if owned:
        import redis
        redis_client = redis.Redis.from_url(os.environ.get('REDIS_URL') or 'redis://127.0.0.1:6379/0', socket_timeout=2, socket_connect_timeout=2)
    try:
        if symbols is None:
            compact = _day(trade_date).replace('-', '') if trade_date else date.today().strftime('%Y%m%d')
            symbols = redis_client.smembers(f'q2:active:{compact}')
        names = sorted({_text(symbol) for symbol in symbols})
        if not names:
            return {}
        pipe = redis_client.pipeline(transaction=False)
        for symbol in names:
            pipe.hmget(f'{q2_prefix}{symbol}', *Q2_KPL_FIELDS)
        result = {}
        for symbol, row in zip(names, pipe.execute(), strict=True):
            snapshot = parse_q2_kpl_factors(symbol, dict(zip(Q2_KPL_FIELDS, row, strict=True)))
            if snapshot is not None:
                result[symbol] = snapshot
        return result
    finally:
        if owned:
            redis_client.close()


def default_kpl_factors_dir(core_data_root=None) -> Path:
    return Path(core_data_root or os.environ.get('CORE_DATA_ROOT') or Path.home() / 'core-data').expanduser() / 'kpl_factors'


def load_pit_kpl_snapshot(trade_date: str, slice_label: str | None = None, *, factors_dir=None) -> dict[str, dict[str, Any]] | list[dict[str, Any]]:
    path = Path(factors_dir).expanduser() if factors_dir is not None else default_kpl_factors_dir()
    path = path / f'{_day(trade_date)}.jsonl.gz'
    if not path.exists():
        return [] if slice_label is None else {}
    summaries = []
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        for line in stream:
            record = json.loads(line)
            if slice_label is None:
                summaries.append({'slice': record['slice'], 'captured_at': record['captured_at'], 'row_count': len(record['rows'])})
            elif record['slice'] == slice_label:
                result = {}
                for row in record['rows']:
                    columns = dict(zip(record['columns'], row, strict=True))
                    q2 = dict(columns)
                    for q2_name, archive_name in (('tr', 'tr_bp'), ('avr', 'avr_bp'), ('kspd', 'kspd_bp'), ('vr', 'vr_bp'), ('amnet', 'auc_net'), ('aamt', 'auc_amt'), ('kamt2m', 'kamt2m')):
                        q2[q2_name] = columns.get(archive_name)
                    symbol = _text(columns['code'])
                    snapshot = parse_q2_kpl_factors(symbol, q2)
                    if snapshot is not None:
                        columns.update(snapshot.to_dict())
                    result[symbol] = columns
                return result
    return summaries if slice_label is None else {}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--symbols', required=True, help='Comma-separated stock symbols')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    rows = {symbol: snapshot.to_dict() for symbol, snapshot in fetch_live_kpl_factors(args.symbols.split(',')).items()}
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, sort_keys=True))
    else:
        for symbol, row in rows.items():
            print(f'{symbol}: {row}')


if __name__ == '__main__':
    main()
