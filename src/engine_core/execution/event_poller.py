"""Persistent event polling with interruptible retry delays."""
import threading

from .qmt_client import QMTUnavailableError, QMTValidationError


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

    def run_once(self):
        result = self.client.events(after=self.store.cursor(), wait=self.wait_seconds)
        self.store.apply_events_batch(result['events'], result['next'])
        self._failures = 0
        return result

    def run_forever(self, max_batches=None, stop_event=None):
        if max_batches is not None and (isinstance(max_batches, bool) or not isinstance(max_batches, int) or max_batches < 1):
            raise QMTValidationError('max_batches must be positive')
        stop = stop_event if stop_event is not None else threading.Event()
        batches = 0
        while not stop.is_set() and (max_batches is None or batches < max_batches):
            try:
                self.run_once()
                batches += 1
            except (QMTUnavailableError, TimeoutError, OSError):
                delay = self.backoff_schedule[min(self._failures, len(self.backoff_schedule) - 1)]
                self._failures += 1
                if stop.wait(delay):
                    break
