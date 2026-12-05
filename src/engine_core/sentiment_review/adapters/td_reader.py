"""Explicit read-only TDengine boundary; importing this module requires no taos."""
from datetime import date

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
        time.fromisoformat(cutoff)
        import taos
        auction = time.fromisoformat(cutoff) <= time(9, 25, 5)
        start = min(cutoff, '09:25:00') if auction else '09:24:59'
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
                    cur.execute(f"SELECT {cols} FROM market_data1.stock_tick_v2 WHERE ts >= '{day} {start}' AND ts <= '{day} {cutoff}' PARTITION BY symbol")
                    names = [item[0].lower().removeprefix('last_row(').removesuffix(')') for item in cur.description]
                    rows = [dict(zip(names, row)) for row in cur.fetchall()]
                    if not rows:
                        fields = ('LAST_ROW(px_milli) AS o_milli, LAST_ROW(px_milli) AS h_milli, LAST_ROW(px_milli) AS l_milli, LAST_ROW(vol_lots) AS vol_units, LAST_ROW(row_amt_yuan) AS amt_yuan' if auction else
                                  'FIRST(px_milli) AS o_milli, MAX(px_milli) AS h_milli, MIN(px_milli) AS l_milli, SUM(vol_lots) AS vol_units, SUM(row_amt_yuan) AS amt_yuan')
                        cur.execute(f"SELECT symbol, LAST_ROW(ts) AS ts, LAST_ROW(px_milli) AS px_milli, {fields} FROM stock_tick_history_2026.kaipanla_fenbi2 WHERE ts >= '{day} {start}' AND ts <= '{day} {cutoff}' PARTITION BY symbol")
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
            return store.read_latest('plate_members') if retrospective else store.read_as_of('plate_members', asof)

    def read_stock_static(self, asof=None, retrospective=False):
        import taos
        from engine_core.data_pipeline.reference_snapshot_td import ReferenceSnapshotStore
        with ReferenceSnapshotStore(connect=lambda: taos.connect(**self.connect_options)) as store:
            return store.read_latest('stock_static') if retrospective or asof is None else store.read_as_of('stock_static', asof)
