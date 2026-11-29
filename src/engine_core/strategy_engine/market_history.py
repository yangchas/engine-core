"""Read-only pre-open market history and optional external synchronization."""
import json
import subprocess
from datetime import date, timedelta
from pathlib import Path

CALENDAR = Path('/home/exedev/core-data/trade_calendar/calendar.json')
SYNC_SCRIPT = '/home/exedev/validation/stock-chaos-market-history-2026/sync_market_history.sh'


def run_market_history_sync(*, verify_only=False, from_date=None, through_date=None,
                            script_path=SYNC_SCRIPT, runner=None, timeout=300):
    command = ['bash', str(script_path)]
    if verify_only:
        command.append('--verify-only')
    for flag, value in (('--from', from_date), ('--through', through_date)):
        if value is not None:
            command.extend((flag, date.fromisoformat(str(value)).isoformat()))
    result = (runner or subprocess.run)(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f'market history sync failed (exit {result.returncode}): {result.stderr or result.stdout}')
    blocks = {}
    decoder = json.JSONDecoder()
    output = result.stdout or ''
    pos = 0
    while pos < len(output):
        start = output.find('{', pos)
        if start < 0:
            break
        try:
            block, end = decoder.raw_decode(output, start)
        except json.JSONDecodeError:
            pos = start + 1
            continue
        if isinstance(block, dict) and block.get('stage'):
            blocks[block['stage']] = block
        pos = end
    return blocks


def _query(sql, td_config):
    import taos
    conn = taos.connect(config=str(td_config))
    try:
        cursor = conn.cursor()
        try:
            cursor.execute(sql)
            names = [item[0] for item in cursor.description]
            return [dict(zip(names, row)) for row in cursor.fetchall()]
        finally:
            cursor.close()
    finally:
        conn.close()


def load_preopen_market_history(trade_date, td_config, *, prev_date=None, query_fn=None):
    day = date.fromisoformat(str(trade_date))
    if prev_date is None:
        calendar = json.loads(CALENDAR.read_text(encoding='utf-8'))
        previous = [date.fromisoformat(row['d']) for row in calendar['days'] if row['t'] == 1 and date.fromisoformat(row['d']) < day]
        if not previous:
            raise ValueError(f'no previous trading date for {day}')
        prev = max(previous)
    else:
        prev = date.fromisoformat(str(prev_date))
    if prev >= day:
        raise ValueError('prev_date must precede trade_date')
    query = query_fn or _query
    rows = query('SELECT symbol, period_start_date, period_end_date, first_request_date '
                 'FROM stock_market_history_2026.key_monitoring_period_v1', td_config)
    active, newly = set(), set()
    for row in rows:
        symbol = row['symbol']
        start, end, first = (row.get(k) for k in ('period_start_date', 'period_end_date', 'first_request_date'))
        if not symbol or not start or not end or not first:
            continue
        start, end, first = (date.fromisoformat(str(v)) for v in (start, end, first))
        if first < day:
            if start <= day <= end:
                active.add(str(symbol))
            if start == prev:
                newly.add(str(symbol))
    next_day = prev + timedelta(days=1)
    counts = query('SELECT count(*) AS row_count FROM stock_market_history_2026.dragon_tiger_daily_v2 '
                   f"WHERE ts >= '{prev} 00:00:00' AND ts < '{next_day} 00:00:00'", td_config)
    count = int(counts[0]['row_count'])
    return {'trade_date': day.isoformat(), 'prev_date': prev.isoformat(),
            'active_monitoring_symbols': sorted(active), 'active_monitoring_count': len(active),
            'newly_monitored_symbols': sorted(newly),
            'regulatory_regime': 'HIGH_PRESSURE' if len(active) >= 3 or newly else 'NORMAL',
            'dragon_tiger_prev_count': count, 'status': 'ready' if count > 0 else 'degraded'}


def write_preopen_market_history_artifact(snapshot, out_dir):
    day = date.fromisoformat(snapshot['trade_date']).isoformat()
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / f'{day}.json'
    temp = path.with_suffix('.json.tmp')
    temp.write_text(json.dumps(snapshot, ensure_ascii=False, allow_nan=False, sort_keys=True) + '\n', encoding='utf-8')
    temp.replace(path)
    return path
