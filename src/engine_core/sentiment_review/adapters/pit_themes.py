"""Event-date theme lookup for explicitly retrospective research only."""
from bisect import bisect_left
from collections import defaultdict


class PITLimitUpThemeTracker:
    def __init__(self, records):
        events = defaultdict(list)
        for record in sorted(records, key=lambda r: str(r.get('trade_date') or '')):
            day = record.get('trade_date')
            bans = record.get('his_bans')
            if not day or not isinstance(bans, dict):
                continue
            for envelope in bans.values():
                if not isinstance(envelope, dict) or not envelope.get('ok'):
                    continue
                data = envelope.get('data')
                info = data.get('info') if isinstance(data, dict) else None
                if not isinstance(info, list) or not info or not isinstance(info[0], list):
                    continue
                for row in info[0]:
                    if not isinstance(row, list) or len(row) <= 19 or not isinstance(row[0], str):
                        continue
                    events[row[0]].append((str(day), dict(symbol=row[0], name=row[1],
                        primary_theme=row[5], reasons=row[12], plate_id=row[19])))
        self._events = dict(events)
        self._dates = {symbol: [day for day, _ in rows] for symbol, rows in events.items()}

    def get_theme_asof(self, symbol: str, asof_date: str):
        index = bisect_left(self._dates.get(symbol, ()), asof_date) - 1
        return dict(self._events[symbol][index][1]) if index >= 0 else None
