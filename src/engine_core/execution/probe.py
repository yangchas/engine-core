"""Bounded order/cancel probe for the QMT gateway."""
from datetime import datetime, time as clock_time
from email.message import EmailMessage
import math
import time
from zoneinfo import ZoneInfo

from .qmt_client import validate_order_request
from ..strategy_engine.mailer import RECIPIENT, send_shadow_email

_ZONE = ZoneInfo('Asia/Shanghai')


def _inspect(response):
    if not isinstance(response, dict):
        raise ValueError('invalid gateway response')
    if (response.get('reconcile_required') or response.get('cancel_reconcile_required')
            or response.get('status_uncertain') or response.get('state') in ('RECONCILE_REQUIRED', 'FAILED', 'REJECTED')
            or response.get('status') in ('RECONCILE_REQUIRED', 'FAILED', 'REJECTED')
            or response.get('ok') is False):
        raise ValueError('gateway reported failure or reconciliation required')
    return response


def run_qmt_probe(client, *, code='600157.SH', qty=100, price_mode='4', timeout_seconds=60.0,
                  poll_interval=2.0, alert_on_fail=True, dry_run=False, now=None,
                  allow_any_time=False, email_sender=None):
    def local_now():
        value = now if now is not None else datetime.now(_ZONE)
        return value.replace(tzinfo=_ZONE) if value.tzinfo is None else value.astimezone(_ZONE)

    started = local_now()
    request_id = f'probe_{started:%Y%m%d_%H%M%S}'
    step = 'safety'
    try:
        def check_window():
            if not dry_run and not allow_any_time and not (clock_time(9, 15, 5) <= local_now().time() <= clock_time(9, 18, 45)):
                raise ValueError('outside safe submission window')

        check_window()
        if not isinstance(qty, int) or isinstance(qty, bool) or qty != 100 or price_mode != '4':
            raise ValueError('probe requires 100 shares and auction price mode 4')
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0 or not math.isfinite(poll_interval) or poll_interval <= 0:
            raise ValueError('invalid polling limits')
        orders = [{'code': code, 'command': f'1{price_mode}0{qty:05d}'}]
        validate_order_request(request_id, orders)
        step = 'health'
        _inspect(client.health())
        step = 'assets'
        _inspect(client.assets())
        if dry_run:
            return {'status': 'DRY_RUN_OK'}
        check_window()
        step = 'submit'
        _inspect(client.submit_order(request_id, orders))
        deadline = time.monotonic() + timeout_seconds
        step = 'order_sysid'
        while True:
            response = _inspect(client.order_status(request_id))
            broker_orders = response.get('broker_orders', [])
            if not isinstance(broker_orders, list):
                raise ValueError('invalid broker orders')
            sysid = None
            for order in broker_orders:
                _inspect(order)
                status = str(order.get('status_code', order.get('status', '')))
                if status in ('56', '57'):
                    raise ValueError('order filled or rejected')
                if status in ('53', '54'):
                    raise ValueError('order already canceled before probe cancellation')
                if order.get('order_sysid'):
                    sysid = str(order['order_sysid'])
                    break
            if sysid:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError('order identifier timeout')
            time.sleep(min(poll_interval, max(0, deadline - time.monotonic())))
        step = 'cancel'
        cancel_id = 'cancel_' + request_id
        _inspect(client.cancel(cancel_id, order_sysid=sysid))
        step = 'confirm_cancel'
        while True:
            response = _inspect(client.order_status(request_id))
            broker_orders = response.get('broker_orders', [])
            if not isinstance(broker_orders, list):
                raise ValueError('invalid broker orders')
            for order in broker_orders:
                _inspect(order)
                if str(order.get('order_sysid', '')) != sysid:
                    continue
                status = str(order.get('status_code', order.get('status', '')))
                if status in ('53', '54'):
                    return {'status': 'OK', 'request_id': request_id, 'order_status': int(status)}
                if status in ('56', '57'):
                    raise ValueError('order filled or rejected')
            _inspect(client.cancellation_status(cancel_id))
            if time.monotonic() >= deadline:
                raise TimeoutError('cancellation confirmation timeout')
            time.sleep(min(poll_interval, max(0, deadline - time.monotonic())))
    except Exception as exc:
        # Upstream exception messages and response bodies can contain credentials.
        result = {'status': 'FAILED', 'step': step, 'error': type(exc).__name__}
        if alert_on_fail and not dry_run:
            msg = EmailMessage()
            msg['To'] = RECIPIENT
            msg['Subject'] = f'[Cobra告警] QMT下单链路探活失败 ({started:%Y-%m-%d})'
            msg.set_content(f'QMT probe failed. Step: {step}; error: {type(exc).__name__}. Request: {request_id}')
            try:
                (email_sender or send_shadow_email)(msg)
            except Exception:
                result['alert'] = 'FAILED'
        return result
