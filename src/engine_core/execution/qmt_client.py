"""Small, fail-closed client for the QMT HTTP gateway."""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request


class QMTError(Exception):
    pass


class QMTAuthError(QMTError):
    pass


class QMTUnavailableError(QMTError):
    pass


class QMTConflictError(QMTError):
    pass


class QMTValidationError(QMTError):
    pass


class QMTReconcileRequiredError(QMTError):
    pass


def validate_request_id(request_id):
    if not isinstance(request_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', request_id, re.ASCII):
        raise QMTValidationError('invalid request_id')


def encode_payload(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(',', ':'), sort_keys=True).encode('utf-8')


def validate_order_request(request_id, orders):
    validate_request_id(request_id)
    if not isinstance(orders, list) or not 1 <= len(orders) <= 8:
        raise QMTValidationError('orders must contain 1 to 8 items')
    seen, modes, total = set(), set(), 0
    for item in orders:
        if not isinstance(item, dict) or set(item) != {'code', 'command'}:
            raise QMTValidationError('invalid order fields')
        code, command = item['code'], item['command']
        if not isinstance(code, str) or not re.fullmatch(r'[0-9]{6}\.(SH|SZ)', code, re.ASCII):
            raise QMTValidationError('invalid security code')
        if not isinstance(command, str) or not re.fullmatch(r'[1-4][1-4]0[0-9]{5}', command, re.ASCII):
            raise QMTValidationError('invalid command')
        action, mode, value = command[0], command[1], int(command[3:])
        if (action == '1' and value == 0 or action == '2' and not 1 <= value <= 10000
                or action in '34' and value != 0 or action == '4' and code != '600000.SH'):
            raise QMTValidationError('invalid command value')
        if len(orders) > 1 and (action != '2' or code in seen):
            raise QMTValidationError('invalid basket')
        seen.add(code)
        modes.add(mode)
        if action == '2':
            total += value
    if total > 10000 or ('4' in modes and len(modes) > 1):
        raise QMTValidationError('invalid basket allocation or price mode')
    payload = {'request_id': request_id, 'orders': orders}
    if len(encode_payload(payload)) > 8192:
        raise QMTValidationError('payload exceeds 8192 bytes')
    return payload


class QMTClient:
    def __init__(self, url=None, token=None, timeout=30, store=None, opener=None):
        self.url = (url or os.environ.get('QMT_URL') or 'http://100.127.56.121:8765').rstrip('/')
        self._token = token if token is not None else os.environ.get('QMT_GATEWAY_TOKEN')
        if not self._token:
            raise QMTAuthError('gateway token missing')
        self.timeout, self.store, self._opener = timeout, store, opener or urllib.request.urlopen

    def _request(self, method, path, payload=None, timeout=None):
        data = encode_payload(payload) if payload is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method,
            headers={'Authorization': 'Bearer ' + self._token, 'Content-Type': 'application/json'})
        try:
            with self._opener(req, timeout=timeout or self.timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            cls = {400: QMTValidationError, 401: QMTAuthError, 403: QMTAuthError,
                   409: QMTConflictError, 503: QMTUnavailableError}.get(exc.code, QMTError)
            raise cls(f'gateway HTTP {exc.code}') from None
        except (OSError, TimeoutError, ValueError) as exc:
            raise QMTUnavailableError(f'gateway request failed ({type(exc).__name__})') from None

    def health(self):
        return self._request('GET', '/health')

    def positions(self):
        return self._request('GET', '/v1/positions')

    def assets(self):
        return self._request('GET', '/v1/assets')

    def order_status(self, request_id):
        validate_request_id(request_id)
        return self._request('GET', '/v1/orders/' + request_id)

    def cancellation_status(self, request_id):
        validate_request_id(request_id)
        return self._request('GET', '/v1/cancellations/' + request_id)

    def submit_order(self, request_id, orders):
        payload = validate_order_request(request_id, orders)
        if self.store is None:
            raise QMTError('persistent store required for submissions')
        self.store.reserve_order(payload)
        result = self._request('POST', '/v1/orders', payload)
        self.store.record_response('order', request_id, result)
        return result

    def cancel(self, request_id, *, order_sysid=None, scope=None):
        validate_request_id(request_id)
        if not ((isinstance(order_sysid, str) and order_sysid and scope is None) or (order_sysid is None and scope == 'all')):
            raise QMTValidationError('specify order_sysid or scope=all')
        payload = {'request_id': request_id, **({'order_sysid': order_sysid} if order_sysid else {'scope': scope})}
        if self.store is None:
            raise QMTError('persistent store required for submissions')
        self.store.reserve_cancel(payload)
        result = self._request('POST', '/v1/cancellations', payload)
        self.store.record_response('cancel', request_id, result)
        return result

    def events(self, after=0, wait=25):
        if not isinstance(after, int) or isinstance(after, bool) or after < 0 or not isinstance(wait, int) or isinstance(wait, bool) or not 0 <= wait <= 25:
            raise QMTValidationError('invalid event cursor or wait')
        return self._request('GET', '/v1/events?' + urllib.parse.urlencode({'after': after, 'wait': wait}), timeout=max(self.timeout, wait + 5))

    def poll(self, wait=25):
        if self.store is None:
            raise QMTError('persistent store required for polling')
        result = self.events(self.store.cursor(), wait)
        self.store.apply_events_batch(result['events'], result['next'])
        return result
