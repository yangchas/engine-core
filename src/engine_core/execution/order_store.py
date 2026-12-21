"""Transactional local idempotency ledger and event cursor."""
import hashlib
import json
import sqlite3
from contextlib import contextmanager

from .qmt_client import QMTConflictError, QMTReconcileRequiredError, QMTValidationError, encode_payload

TERMINAL_OUTCOMES = {53: 'partially_canceled', 54: 'canceled', 56: 'filled', 57: 'rejected'}


def parse_status(value):
    if isinstance(value, bool):
        raise QMTValidationError('invalid status')
    try:
        code = int(value)
    except (TypeError, ValueError):
        raise QMTValidationError('invalid status') from None
    if str(value) != str(code) or not 49 <= code <= 57:
        raise QMTValidationError('invalid status')
    return code, TERMINAL_OUTCOMES.get(code)


class QMTStateStore:
    def __init__(self, db_path):
        self.db = sqlite3.connect(db_path, timeout=30)
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS order_requests (request_id TEXT PRIMARY KEY, payload_sha256 TEXT NOT NULL, orders_json TEXT NOT NULL, state TEXT NOT NULL, order_id TEXT, order_sysid TEXT, status_code INTEGER, outcome TEXT, reconcile_required INTEGER DEFAULT 0, response_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS cancel_requests (request_id TEXT PRIMARY KEY, payload_sha256 TEXT NOT NULL, target_sysid TEXT, scope TEXT, state TEXT NOT NULL, reconcile_required INTEGER DEFAULT 0, response_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS processed_events (event_id INTEGER PRIMARY KEY, request_id TEXT, event_type TEXT, raw_json TEXT, received_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS poller_cursor (name TEXT PRIMARY KEY, next_after INTEGER NOT NULL, updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS reconciliation (request_id TEXT PRIMARY KEY, active INTEGER NOT NULL);
        ''')
        self.db.commit()

    @contextmanager
    def _transaction(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def close(self):
        self.db.close()

    def has_unresolved_reconcile(self):
        return bool(self.db.execute('SELECT 1 FROM reconciliation WHERE active=1 LIMIT 1').fetchone())

    def clear_reconcile(self, request_id):
        with self._transaction():
            self.db.execute('UPDATE reconciliation SET active=0 WHERE request_id=?', (request_id,))
            for table in ('order_requests', 'cancel_requests'):
                self.db.execute(f'UPDATE {table} SET reconcile_required=0, updated_at=CURRENT_TIMESTAMP WHERE request_id=?', (request_id,))

    def _reserve(self, kind, payload):
        table = 'order_requests' if kind == 'order' else 'cancel_requests'
        other = 'cancel_requests' if kind == 'order' else 'order_requests'
        rid = payload['request_id']
        digest = hashlib.sha256(encode_payload(payload)).hexdigest()
        with self._transaction():
            if self.has_unresolved_reconcile():
                raise QMTReconcileRequiredError('unresolved reconciliation')
            if self.db.execute(f'SELECT 1 FROM {other} WHERE request_id=?', (rid,)).fetchone():
                raise QMTConflictError('request_id already used by another request')
            row = self.db.execute(f'SELECT payload_sha256 FROM {table} WHERE request_id=?', (rid,)).fetchone()
            if row and row[0] != digest:
                raise QMTConflictError('request_id payload conflict')
            if not row:
                if kind == 'order':
                    self.db.execute('INSERT INTO order_requests(request_id,payload_sha256,orders_json,state) VALUES(?,?,?,?)', (rid,digest,encode_payload(payload['orders']).decode(),'RESERVED'))
                else:
                    self.db.execute('INSERT INTO cancel_requests(request_id,payload_sha256,target_sysid,scope,state) VALUES(?,?,?,?,?)', (rid,digest,payload.get('order_sysid'),payload.get('scope'),'RESERVED'))

    def reserve_order(self, payload):
        self._reserve('order', payload)

    def reserve_cancel(self, payload):
        self._reserve('cancel', payload)

    def _trip(self, rid):
        if not isinstance(rid, str) or not rid:
            rid = ':unattributed_reconciliation:'
        self.db.execute('INSERT INTO reconciliation VALUES(?,1) ON CONFLICT(request_id) DO UPDATE SET active=1', (rid,))
        for table in ('order_requests', 'cancel_requests'):
            self.db.execute(f'UPDATE {table} SET reconcile_required=1, updated_at=CURRENT_TIMESTAMP WHERE request_id=?', (rid,))

    def record_response(self, kind, request_id, response):
        table = 'order_requests' if kind == 'order' else 'cancel_requests'
        with self._transaction():
            self.db.execute(f'UPDATE {table} SET response_json=?, state=?, updated_at=CURRENT_TIMESTAMP WHERE request_id=?', (encode_payload(response).decode(), str(response.get('state', response.get('status', 'RECEIVED'))), request_id))
            if (response.get('reconcile_required') or response.get('cancel_reconcile_required')
                    or response.get('status_uncertain')
                    or response.get('state') == 'RECONCILE_REQUIRED'
                    or response.get('status') == 'RECONCILE_REQUIRED'):
                self._trip(request_id)

    def cursor(self, name='default'):
        row = self.db.execute('SELECT next_after FROM poller_cursor WHERE name=?', (name,)).fetchone()
        return row[0] if row else 0

    def pending_order_requests(self, limit=10):
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise QMTValidationError('invalid limit')
        return [row[0] for row in self.db.execute("""SELECT request_id FROM order_requests
            WHERE outcome IS NULL AND state NOT IN ('submission_window_closed', 'expired',
            'reconcile_required', 'cancel_reconcile_required', 'status_uncertain')
            AND reconcile_required = 0 ORDER BY updated_at ASC, request_id ASC LIMIT ?""", (limit,))]

    def apply_order_status(self, request_id, status_resp):
        if not isinstance(status_resp, dict) or status_resp.get('request_id') != request_id:
            raise QMTValidationError('invalid status response request_id')
        orders, events = status_resp.get('broker_orders', []), status_resp.get('events', [])
        if not isinstance(orders, list) or not isinstance(events, list) or any(not isinstance(row, dict) for row in orders + events):
            raise QMTValidationError('invalid status response entries')
        parsed = [(row, *parse_status(row.get('status_code', row.get('status')))) for row in orders]
        for event in events:
            if event.get('type') == 'order' and ('status' in event or 'status_code' in event):
                parse_status(event.get('status_code', event.get('status')))
        uncertain = any(row.get('reconcile_required') or row.get('cancel_reconcile_required') or row.get('status_uncertain') or row.get('type') in ('reconcile_required', 'cancel_reconcile_required', 'status_uncertain') or row.get('state') == 'RECONCILE_REQUIRED' or row.get('status') == 'RECONCILE_REQUIRED' for row in [status_resp, *events, *orders])
        with self._transaction():
            existing = self.db.execute('SELECT orders_json, status_code, reconcile_required FROM order_requests WHERE request_id=?', (request_id,)).fetchone()
            if existing is None:
                raise QMTValidationError('unknown request_id')
            expected = {row['code'] for row in json.loads(existing[0])}
            actual = [row.get('code') for row, _, _ in parsed]
            complete = len(actual) == len(expected) and set(actual) == expected
            chosen = next((entry for code in (57, 54, 53) for entry in reversed(parsed) if entry[1] == code), None)
            if chosen is None and complete and parsed and all(entry[1] == 56 for entry in parsed):
                chosen = parsed[-1]
            if chosen is None:
                chosen = next((entry for entry in reversed(parsed) if entry[1] not in TERMINAL_OUTCOMES), None)
            closed = next((event['type'] for event in reversed(events) if event.get('type') in ('expired', 'submission_window_closed')), None)
            state = 'order' if chosen and chosen[1] in TERMINAL_OUTCOMES else (closed or (status_resp.get('state') if isinstance(status_resp.get('state'), str) else 'RECEIVED'))
            row, code, outcome = chosen if chosen else ({}, None, None)
            self.db.execute('UPDATE order_requests SET state=?,status_code=?,outcome=?,order_sysid=COALESCE(?,order_sysid),order_id=COALESCE(?,order_id),updated_at=CURRENT_TIMESTAMP WHERE request_id=?', (state, code, outcome, row.get('order_sysid'), status_resp.get('order_id'), request_id))
            if uncertain:
                self._trip(request_id)
            return {'rejected': code == 57 and existing[1] != 57, 'reconcile_required': bool(uncertain and not existing[2])}

    def apply_events_batch(self, events, next_cursor, name='default'):
        if not isinstance(events, list) or not isinstance(next_cursor, int) or isinstance(next_cursor, bool) or next_cursor < 0 or len(events) > 500:
            raise QMTValidationError('invalid event batch')
        with self._transaction():
            if next_cursor < self.cursor(name):
                raise QMTValidationError('cursor moved backwards')
            for event in events:
                if not isinstance(event, dict) or not isinstance(event.get('event_id'), int) or isinstance(event['event_id'], bool):
                    raise QMTValidationError('invalid event_id')
                data = event.get('data')
                if not isinstance(data, dict):
                    raise QMTValidationError('invalid event data')
                rid = event.get('request_id', data.get('request_id'))
                typ = data.get('type')
                inserted = self.db.execute('INSERT OR IGNORE INTO processed_events(event_id,request_id,event_type,raw_json) VALUES(?,?,?,?)', (event['event_id'], rid, typ, encode_payload(event).decode())).rowcount
                if not inserted:
                    continue
                if typ in ('reconcile_required', 'cancel_reconcile_required', 'status_uncertain') or data.get('status_uncertain') or data.get('reconcile_required'):
                    self._trip(rid)
                if isinstance(data.get('order'), dict) and data['order'].get('status_uncertain'):
                    self._trip(rid)
                if rid:
                    table = 'cancel_requests' if isinstance(typ, str) and typ.startswith('cancel_') else 'order_requests'
                    self.db.execute(f'UPDATE {table} SET state=?, updated_at=CURRENT_TIMESTAMP WHERE request_id=?', (typ or 'event', rid))
                    order = data.get('order', data)
                    if isinstance(order, dict):
                        status = order.get('status_code', order.get('status'))
                        if status is not None:
                            code, outcome = parse_status(status)
                            self.db.execute('UPDATE order_requests SET status_code=?,outcome=?,order_sysid=COALESCE(?,order_sysid),order_id=COALESCE(?,order_id),updated_at=CURRENT_TIMESTAMP WHERE request_id=?', (code,outcome,order.get('order_sysid'),order.get('broker_order_id'),rid))
                        elif order.get('order_sysid'):
                            self.db.execute('UPDATE order_requests SET order_sysid=?,updated_at=CURRENT_TIMESTAMP WHERE request_id=?', (order['order_sysid'],rid))
            self.db.execute('INSERT INTO poller_cursor(name,next_after) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET next_after=excluded.next_after,updated_at=CURRENT_TIMESTAMP', (name,next_cursor))
