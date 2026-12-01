"""Read-only pre-open market history and optional external synchronization."""
import json
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

CALENDAR = Path('/home/exedev/core-data/trade_calendar/calendar.json')
KAIPANLA_SRC = Path('/home/exedev/validation/stock-chaos-api/src/src')

# Frozen from Phase 31 seat-style OOS study; exact source seat names.
PREMIUM_SEATS = frozenset(['东方证券无锡梁清路', '中国银河证券宜昌新世纪', '东莞证券常熟东南大道', '东北证券佛山分公司', '国泰海通证券上海浦东新区锦康路', '华鑫证券成都交子大道', '华鑫证券绍兴胜利东路', '华鑫证券上海宛平南路', '东亚前海证券深圳分公司', '中国银河证券北京陶然桥', '国泰海通证券成都北一环路', '开源证券西安太华路', '国泰海通证券武汉紫阳东路', '开源证券西安西大街', '中信建投证券福州东街'])
TOXIC_SEATS = frozenset(['平安证券深圳香蜜湖', '广发证券广州寺右新马路', '国信证券浙江互联网分公司', '国信证券深圳红岭中路', '中国中金财富证券广州番禺东兴路', '东方财富证券拉萨东环路第二', '东方财富证券拉萨东城区江苏大道', '东方财富证券拉萨团结路第一', '东方财富证券拉萨金融城南环路', '东吴证券上海西藏南路', '中国银河证券北京中关村大街', '华泰证券宁波柳汀街', '广发证券郑州农业路', '东方财富证券昌都两江大道', '中国银河证券北京学院南路', '东方财富证券山南香曲东路'])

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


def _preopen_deviation(prev, td_config, query_fn):
    from engine_core.sentiment_review.factors.abnormal_deviation import (
        board_rule_for_symbol, compute_abnormal_deviation_series,
    )
    empty = {'sev_pos_trigger_count': 0, 'sev_pos_trigger_symbols': [],
             'high_board_crowd_alert': None, 'deviation_benchmark_mode': None,
             'prev_daily_kline_count': 0, 'near_severe_symbols': [], 'near_severe_rooms': {}}
    start = prev - timedelta(days=65)
    try:
        if query_fn is None:
            from engine_core.sentiment_review.adapters.td_reader import TDReader
            rows = TDReader(config=td_config).read('daily_kline', start.isoformat(), prev.isoformat())
        else:
            rows = query_fn('SELECT ts, symbol, close FROM core_data.daily_kline_v1 '
                            f"WHERE ts >= '{start} 00:00:00' AND ts < '{prev + timedelta(days=1)} 00:00:00'", td_config)
        bars = {}
        prev_symbols = set()
        for row in rows:
            try:
                day = date.fromisoformat(str(row.get('ts', ''))[:10])
                symbol = str(row['symbol'] or '')
                if not symbol:
                    continue
                if day == prev:
                    prev_symbols.add(symbol)
                board_rule_for_symbol(symbol)
            except (ValueError, KeyError, TypeError):
                continue
            if start <= day <= prev:
                bars.setdefault(day.isoformat(), {})[symbol] = {'close': row.get('close')}
        empty['prev_daily_kline_count'] = len(prev_symbols)
        if len(prev_symbols) < 3000 or prev.isoformat() not in bars:
            return empty
        result = compute_abnormal_deviation_series(bars)[prev.isoformat()]
        near = sorted(((row['sev_pos_room_10d_pct'], sym) for sym, row in result.get('symbols', {}).items() if row.get('sev_pos_triggered') is not True and isinstance(row.get('sev_pos_room_10d_pct'), (int, float)) and 0 < row['sev_pos_room_10d_pct'] <= 12), key=lambda item: (item[0], item[1]))[:5]
        return {'near_severe_symbols': [sym for _, sym in near], 'near_severe_rooms': {sym: room for room, sym in near}} | {key: result[key] for key in ('sev_pos_trigger_count', 'sev_pos_trigger_symbols', 'high_board_crowd_alert')} | {'deviation_benchmark_mode': result['benchmark_mode'], 'prev_daily_kline_count': len(prev_symbols)}
    except Exception:
        return empty


def _fetch_live_key_monitoring_rows():
    try:
        if KAIPANLA_SRC.is_dir() and str(KAIPANLA_SRC) not in sys.path:
            sys.path.insert(0, str(KAIPANLA_SRC))
        from kaipanla_plate import KaipanlaClient
        from kaipanla_plate.market_data import KaipanlaMarketDataClient
        payload = KaipanlaMarketDataClient(KaipanlaClient(timeout=10.0, retries=0)).get_key_monitoring_stocks()
    except Exception:
        return []
    rows = []
    for item in payload.get('List') or ():
        if not isinstance(item, (list, tuple)) or len(item) < 4:
            continue
        sym, _, start, end = item[0], item[1], item[2], item[3]
        if sym and start and end:
            rows.append({'symbol': str(sym), 'period_start_date': str(start),
                         'period_end_date': str(end), 'first_request_date': str(start)})
    return rows


def load_preopen_market_history(trade_date, td_config, *, prev_date=None, query_fn=None,
                                strict_historical_pit=False, live_monitoring_fn=None):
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
    rows = list(query('SELECT symbol, period_start_date, period_end_date, first_request_date '
                      'FROM stock_market_history_2026.key_monitoring_period_v1', td_config))
    if not strict_historical_pit:
        if live_monitoring_fn is not None:
            rows.extend(live_monitoring_fn())
        elif query_fn is None and day == datetime.now(ZoneInfo('Asia/Shanghai')).date():
            rows.extend(_fetch_live_key_monitoring_rows())
    active, newly, monitoring_windows = set(), set(), {}
    for row in rows:
        symbol = row['symbol']
        start, end, first = (row.get(k) for k in ('period_start_date', 'period_end_date', 'first_request_date'))
        if not symbol or not start or not end or not first:
            continue
        start, end, first = (date.fromisoformat(str(v)) for v in (start, end, first))
        if first < day or (not strict_historical_pit and first == day):
            if start <= day <= end:
                active.add(str(symbol))
                monitoring_windows[str(symbol)] = f"{start:%m-%d}~{end:%m-%d}"
            if start == prev:
                newly.add(str(symbol))
    next_day = prev + timedelta(days=1)
    counts = query('SELECT count(*) AS row_count FROM stock_market_history_2026.dragon_tiger_daily_v2 '
                   f"WHERE ts >= '{prev} 00:00:00' AND ts < '{next_day} 00:00:00'", td_config)
    count = int(counts[0]['row_count'])
    daily = query('SELECT symbol, amount_yuan, first_reason_net_buy_yuan FROM stock_market_history_2026.dragon_tiger_daily_v2 '
                  f"WHERE ts >= '{prev} 00:00:00' AND ts < '{next_day} 00:00:00'", td_config)
    seats = query('SELECT symbol, side, seat_name, net_buy_yuan FROM stock_market_history_2026.dragon_tiger_seats_v1 '
                  f"WHERE ts >= '{prev} 00:00:00' AND ts < '{next_day} 00:00:00'", td_config)
    from math import isfinite
    tags = {}
    for row in daily:
        symbol = row.get('symbol')
        if not symbol: continue
        amount, net = row.get('amount_yuan'), row.get('first_reason_net_buy_yuan')
        ratio = net / amount if all(isinstance(v, (int, float)) and isfinite(v) for v in (amount, net)) and amount > 0 else None
        tags[str(symbol)] = dict(on_list=True, net_buy_ratio=ratio, has_inst_buy=False,
                                 has_inst_or_hq_sell=False, has_lhasa_buy=False, has_toxic_buy=False, has_premium_buy=False)
    for row in seats:
        tag = tags.get(str(row.get('symbol')))
        if tag is None: continue
        name, side = row.get('seat_name') or '', row.get('side')
        if side == 'buy':
            tag['has_inst_buy'] |= name == '机构专用'
            tag['has_lhasa_buy'] |= name.startswith(('东方财富证券股份有限公司拉萨', '东方财富证券拉萨'))
            tag['has_toxic_buy'] |= name in TOXIC_SEATS
            tag['has_premium_buy'] |= name in PREMIUM_SEATS
        elif side == 'sell':
            tag['has_inst_or_hq_sell'] |= name == '机构专用' or '总部' in name
    deviation = _preopen_deviation(prev, td_config, query_fn)
    return {'trade_date': day.isoformat(), 'prev_date': prev.isoformat(),
            'active_monitoring_symbols': sorted(active), 'active_monitoring_count': len(active),
            'newly_monitored_symbols': sorted(newly),
            'regulatory_regime': 'HIGH_PRESSURE' if len(active) >= 3 or newly or deviation['high_board_crowd_alert'] is True else 'NORMAL',
            'monitoring_windows': monitoring_windows,
            'sev_pos_trigger_times': {sym: prev.strftime('%m-%d') for sym in deviation['sev_pos_trigger_symbols']},
            **deviation, 'dt_seat_tags': tags, 'dragon_tiger_prev_count': count, 'status': 'ready' if count > 0 and deviation['prev_daily_kline_count'] >= 3000 else 'degraded'}


def write_preopen_market_history_artifact(snapshot, out_dir):
    day = date.fromisoformat(snapshot['trade_date']).isoformat()
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / f'{day}.json'
    temp = path.with_suffix('.json.tmp')
    temp.write_text(json.dumps(snapshot, ensure_ascii=False, allow_nan=False, sort_keys=True) + '\n', encoding='utf-8')
    temp.replace(path)
    return path


def read_preopen_market_history_artifact(shadow_dir, trade_date):
    try:
        day = date.fromisoformat(str(trade_date)).isoformat()
        data = json.loads((Path(shadow_dir) / 'preopen_market_history' / f'{day}.json').read_text(encoding='utf-8'))
        if not isinstance(data, dict) or data.get('trade_date') != day or not data.get('prev_date') or date.fromisoformat(data['prev_date']) >= date.fromisoformat(day):
            return None
        return data
    except (OSError, ValueError, TypeError, KeyError):
        return None
