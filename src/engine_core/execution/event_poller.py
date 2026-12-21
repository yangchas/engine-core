"""Persistent event polling with interruptible retry delays."""
import threading

from .qmt_client import QMTError, QMTUnavailableError, QMTValidationError


class QMTEventPoller:
    def __init__(self, client, store, *, wait_seconds=25,
                 backoff_schedule=(1.0, 2.0, 5.0, 15.0, 30.0)):
        if not isinstance(wait_seconds, int) or isinstance(wait_seconds, bool) or not 0 <= wait_seconds <= 25:
            raise QMTValidationError('invalid wait')
        if not backoff_schedule or any(delay < 0 for delay in backoff_schedule):
            raise QMTValidationError('invalid backoff schedule')
        self.client, self.store = client, store
        self.wait_seconds, self.backoff_schedule = wait_seconds, tuple(backoff_schedule)
        self._failures = 0

    def run_once(self, *, alert_on_fail=False, on_alert=None):
        result = self.client.events(after=self.store.cursor(), wait=self.wait_seconds)
        self.store.apply_events_batch(result['events'], result['next'])
        fallback_reasons = set()
        if not result['events'] and all(callable(fn) for fn in (getattr(self.client, 'order_status', None), getattr(self.store, 'pending_order_requests', None), getattr(self.store, 'apply_order_status', None))):
            for request_id in self.store.pending_order_requests(limit=10):
                try:
                    response = self.client.order_status(request_id)
                except (QMTError, TimeoutError, OSError):
                    continue
                discovered = self.store.apply_order_status(request_id, response)
                if discovered['rejected']:
                    fallback_reasons.add('status 57 rejection')
                if discovered['reconcile_required']:
                    fallback_reasons.add('reconcile_required')
        if alert_on_fail and on_alert:
            reasons = fallback_reasons
            for event in result['events']:
                data = event.get('data') or {}
                order = data.get('order') if isinstance(data.get('order'), dict) else data
                if data.get('type') == 'reconcile_required':
                    reasons.add('reconcile_required')
                if any(str(row.get(key, '')) == '57' for row in (data, order) for key in ('status', 'status_code')):
                    reasons.add('status 57 rejection')
            if reasons:
                try:
                    on_alert(', '.join(sorted(reasons)))
                except Exception:
                    pass
        self._failures = 0
        return result

    def run_forever(self, max_batches=None, stop_event=None, *, alert_on_fail=False, on_alert=None):
        if max_batches is not None and (isinstance(max_batches, bool) or not isinstance(max_batches, int) or max_batches < 1):
            raise QMTValidationError('max_batches must be positive')
        stop = stop_event if stop_event is not None else threading.Event()
        batches = 0
        while not stop.is_set() and (max_batches is None or batches < max_batches):
            try:
                self.run_once(alert_on_fail=alert_on_fail, on_alert=on_alert)
                batches += 1
            except (QMTUnavailableError, TimeoutError, OSError):
                delay = self.backoff_schedule[min(self._failures, len(self.backoff_schedule) - 1)]
                self._failures += 1
                if stop.wait(delay):
                    break
