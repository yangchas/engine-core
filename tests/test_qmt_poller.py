import threading

from engine_core.execution.event_poller import QMTEventPoller


def test_qmt_poller_stops_before_poll_when_requested():
    stop = threading.Event()
    stop.set()
    QMTEventPoller(None, None).run_forever(stop_event=stop)
