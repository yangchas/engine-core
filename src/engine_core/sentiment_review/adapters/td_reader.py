"""Explicit read-only TDengine boundary; importing this module requires no taos."""
from datetime import date, datetime
import gzip
import json
import os


def _redis_cache_client():
    try:
        import redis
        options = dict(socket_connect_timeout=0.5, socket_timeout=1.5)
        url = os.environ.get('REDIS_URL')
        if url:
            return redis.Redis.from_url(url, **options)
        return redis.Redis(host=os.environ.get('REDIS_HOST', '127.0.0.1'),
                           port=int(os.environ.get('REDIS_PORT', '6379')),
                           db=int(os.environ.get('REDIS_DB', '0')), **options)
    except Exception:
        return None


def _resolve_members_marker(store, asof, retrospective):
    from engine_core.data_pipeline.td_sink import td_object_missing

    def pit_time(value):
        if not isinstance(value, str) or not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            return parsed.astimezone() if parsed.tzinfo else None
        except ValueError:
            return None

    latest = retrospective or asof is None
    cutoff = None if latest else pit_time(asof)
    if not latest and cutoff is None:
        return None
    try:
        sql = (f"SELECT version,row_count,sha256,available_at FROM {store.database}.reference_snapshot_versions "
               "WHERE dataset='plate_members' AND snapshot_state='ACTIVE' ORDER BY ts DESC")
        markers = store._run(sql + (' LIMIT 1' if latest else ''), fetch='one' if latest else 'all')
    except Exception as exc:
        if td_object_missing(exc):
            return None
        raise
    if latest:
        marker = markers
    else:
        eligible = [(visible, item) for item in markers
                    if (visible := pit_time(item[3])) is not None and visible <= cutoff]
        marker = max(eligible, key=lambda item: item[0])[1] if eligible else None
    return (str(marker[0]), int(marker[1]), str(marker[2])) if marker else None


def _fill_prematch_auction_tick(row):
    stamp = str(row.get('ts') or '')[11:19]
    if not stamp or stamp >= '09:25:00':
        return row
    px, bp1, ap1 = row.get('px_milli'), row.get('bp1_milli'), row.get('ap1_milli')
    bv1, av1 = row.get('bv1'), row.get('av1')
    amt, vol = row.get('amt_yuan'), row.get('vol_units')
    matched_book = (isinstance(bp1, (int, float)) and isinstance(ap1, (int, float))
                    and bp1 > 0 and ap1 > 0 and int(bp1) == int(ap1))
    if (not isinstance(px, (int, float)) or px <= 0) and matched_book:
        px = row['px_milli'] = int(bp1)
    if ((amt is None or amt == 0) and isinstance(px, (int, float)) and px > 0
            and matched_book and isinstance(bv1, (int, float)) and isinstance(av1, (int, float))
            and bv1 > 0 and av1 > 0):
        matched_lots = min(int(bv1), int(av1))
        row['amt_yuan'] = (int(px) * matched_lots * 100) // 1000
        if vol is None or vol == 0:
            row['vol_units'] = matched_lots
    return row


class TDReader:
    TABLES = {'daily_kline': ('core_data.daily_kline_v1', 'ts'),
              'daily_dde': ('core_data.daily_dde_v1', 'ts'),
              'chip': ('core_data.chip_indicators_v1', 'ts'),
              'price_volume': ('core_data.price_volume_indicators_v1', 'ts'),
              'ticks': ('market_data1.stock_tick_v2', 'ts'),
              'limit_up_detail': ('core_data.limit_up_detail_v1', 'trade_date')}
    COLUMNS = {'daily_kline': 'ts,symbol,open,high,low,close,pre_close,pct_chg,amount_yuan,turnover_pct,volume_shares',
               'daily_dde': 'ts,symbol,ddje',
               'chip': 'ts,symbol,profit_ratio,available_at',
               'price_volume': 'ts,symbol,ma20,available_at'}
    def __init__(self, **connect_options):
        self.connect_options = connect_options
        self._pc_cache = {}
        self._pc_fallback_symbols = {}
    def read(self, dataset, start_date, end_date):
        table, column = self.TABLES[dataset]
        start, end = date.fromisoformat(start_date), date.fromisoformat(end_date)
        if end < start: raise ValueError('end_date precedes start_date')
        import taos
        conn = taos.connect(**self.connect_options)
        try:
            cur = conn.cursor()
            try:
                cur.execute(f"SELECT {self.COLUMNS.get(dataset, chr(42))} FROM {table} WHERE {column} >= '{start.isoformat()} 00:00:00' AND {column} < '{(end.fromordinal(end.toordinal()+1)).isoformat()} 00:00:00'")
                names = [item[0] for item in cur.description]
                return [dict(zip(names, row)) for row in cur.fetchall()]
            finally:
                cur.close()
        finally:
            conn.close()

    def read_ticks(self, day, cutoff):
        self._pc_fallback_symbols[(day, cutoff)] = set()
        date.fromisoformat(day)
        from datetime import time
        cut_t = time.fromisoformat(cutoff)
        import taos
        auction = cut_t <= time(9, 25, 5)
        auction_0925 = time(9, 25, 0) <= cut_t <= time(9, 25, 5)
        tick_start = '09:24:30' if auction_0925 else (min(cutoff, '09:25:00') if auction else '09:24:59')
        fenbi_start = min(cutoff, '09:25:00') if auction else '09:24:59'
        cols = ('symbol, LAST_ROW(ts) AS ts, LAST_ROW(px_milli) AS px_milli, LAST_ROW(pc_milli) AS pc_milli, '
                'LAST_ROW(o_milli) AS o_milli, LAST_ROW(h_milli) AS h_milli, LAST_ROW(l_milli) AS l_milli, '
                'LAST_ROW(amt_yuan) AS amt_yuan, LAST_ROW(vol_units) AS vol_units, '
                'LAST_ROW(bp1_milli) AS bp1_milli, LAST_ROW(ap1_milli) AS ap1_milli, '
                'LAST_ROW(bv1) AS bv1, LAST_ROW(av1) AS av1')
        rows = None
        for attempt in range(3):
            conn = taos.connect(**self.connect_options)
            try:
                cur = conn.cursor()
                try:
                    cur.execute(f"SELECT {cols} FROM market_data1.stock_tick_v2 WHERE ts >= '{day} {tick_start}' AND ts <= '{day} {cutoff}' PARTITION BY symbol")
                    names = [item[0].lower().removeprefix('last_row(').removesuffix(')') for item in cur.description]
                    rows = [dict(zip(names, row)) for row in cur.fetchall()]
                    if rows and auction_0925:
                        for row in rows:
                            _fill_prematch_auction_tick(row)
                    if not rows:
                        fields = ('LAST_ROW(px_milli) AS o_milli, LAST_ROW(px_milli) AS h_milli, LAST_ROW(px_milli) AS l_milli, LAST_ROW(vol_lots) AS vol_units, LAST_ROW(row_amt_yuan) AS amt_yuan' if auction else
                                  'FIRST(px_milli) AS o_milli, MAX(px_milli) AS h_milli, MIN(px_milli) AS l_milli, SUM(vol_lots) AS vol_units, SUM(row_amt_yuan) AS amt_yuan')
                        cur.execute(f"SELECT symbol, LAST_ROW(ts) AS ts, LAST_ROW(px_milli) AS px_milli, {fields} FROM stock_tick_history_2026.kaipanla_fenbi2 WHERE ts >= '{day} {fenbi_start}' AND ts <= '{day} {cutoff}' PARTITION BY symbol")
                        names = [item[0] for item in cur.description]
                        rows = [dict(zip(names, row)) for row in cur.fetchall()]
                    if any(row.get('pc_milli') is None for row in rows):
                        if day not in self._pc_cache:
                            cur.execute(f"SELECT symbol, pre_close FROM core_data.daily_kline_v1 WHERE ts >= '{day} 00:00:00' AND ts < '{date.fromordinal(date.fromisoformat(day).toordinal()+1).isoformat()} 00:00:00'")
                            self._pc_cache[day] = {str(symbol): float(pc) * 1000 for symbol, pc in cur.fetchall() if pc is not None}
                        for row in rows:
                            if row.get('pc_milli') is None:
                                row['pc_milli'] = self._pc_cache[day].get(str(row.get('symbol')))
                                self._pc_fallback_symbols.setdefault((day, cutoff), set()).add(str(row.get('symbol')))
                    return rows
                finally:
                    cur.close()
            except taos.error.ProgrammingError as e:
                if ('0x073a' in str(e) or 'memory exhausted' in str(e).lower()) and attempt < 2:
                    import time as _t; _t.sleep(2.0 * (attempt + 1))
                    continue
                raise
            finally:
                conn.close()
        return rows or []

    def read_members(self, asof, retrospective):
        import taos
        from engine_core.data_pipeline.reference_snapshot_td import ReferenceSnapshotStore
        with ReferenceSnapshotStore(connect=lambda: taos.connect(**self.connect_options)) as store:
            marker = _resolve_members_marker(store, asof, retrospective)
            client = _redis_cache_client() if marker else None
            if client is not None:
                try:
                    version, row_count, sha256 = marker
                    raw = client.get(f'core:cache:data:plate_members:{version}')
                    cached = json.loads(gzip.decompress(raw)) if raw else None
                    if (isinstance(cached, dict) and cached.get('version') == version
                            and cached.get('sha256') == sha256 and cached.get('row_count') == row_count
                            and isinstance(cached.get('rows'), list) and len(cached['rows']) == row_count):
                        return cached
                except Exception:
                    pass
            result = store.read_latest('plate_members') if retrospective else store.read_as_of('plate_members', asof)
            if result and result.get('version') and result.get('sha256'):
                try:
                    client = client or _redis_cache_client()
                    if client is not None:
                        payload = json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                        client.set(f"core:cache:data:plate_members:{result['version']}", gzip.compress(payload, compresslevel=1), ex=86400)
                except Exception:
                    pass
            return result

    def read_stock_static(self, asof=None, retrospective=False):
        import taos
        from engine_core.data_pipeline.reference_snapshot_td import ReferenceSnapshotStore
        with ReferenceSnapshotStore(connect=lambda: taos.connect(**self.connect_options)) as store:
            return store.read_latest('stock_static') if retrospective or asof is None else store.read_as_of('stock_static', asof)
