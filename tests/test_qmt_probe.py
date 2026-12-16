from datetime import datetime
import json

from engine_core.execution.probe import run_qmt_probe


def test_outside_window_never_submits():
    class Client:
        def submit_order(self, *args):
            raise AssertionError('must not submit')
    emails = []
    result = run_qmt_probe(Client(), now=datetime(2026, 12, 15, 9, 19, 15), email_sender=emails.append)
    assert result['status'] == 'FAILED'
    assert len(emails) == 1

import pytest

from engine_core.execution import cli


class FakeClient:
    def __init__(self, statuses=None, fail=None):
        self.statuses = iter(statuses or [{'broker_orders': [{'order_sysid': 'id', 'status': 50}]},
                                          {'broker_orders': [{'order_sysid': 'id', 'status': 54}]}])
        self.fail = fail
        self.calls = []

    def call(self, name):
        self.calls.append(name)
        if self.fail == name:
            raise RuntimeError('secret-token')
        return {'ok': True}

    def health(self): return self.call('health')
    def assets(self): return self.call('assets')
    def submit_order(self, request_id, orders):
        self.call('submit')
        assert orders == [{'code': '600157.SH', 'command': '14000100'}]
        return {'state': 'QUEUED'}
    def order_status(self, request_id):
        self.call('order')
        return next(self.statuses)
    def cancel(self, request_id, *, order_sysid):
        self.call('cancel')
        assert order_sysid == 'id'
        return {'state': 'QUEUED'}
    def cancellation_status(self, request_id): return self.call('cancellation')


def run(client, **kwargs):
    emails = []
    result = run_qmt_probe(client, now=datetime(2026, 12, 15, 9, 16),
                           email_sender=emails.append, **kwargs)
    return result, emails


def test_happy_path():
    client = FakeClient()
    result, emails = run(client)
    assert result['status'] == 'OK'
    assert result['order_status'] == 54
    assert client.calls == ['health', 'assets', 'submit', 'order', 'cancel', 'order']
    assert not emails


@pytest.mark.parametrize('step', ['health', 'assets', 'cancel'])
def test_failure_alert_does_not_leak_token(step, monkeypatch):
    monkeypatch.setenv('QMT_GATEWAY_TOKEN', 'secret-token')
    result, emails = run(FakeClient(fail=step))
    assert result['status'] == 'FAILED'
    assert len(emails) == 1
    assert 'secret-token' not in str(emails[0]) + str(result)


def test_timeout_waiting_for_sysid():
    from itertools import repeat
    client = FakeClient()
    client.statuses = repeat({'broker_orders': []})
    result, emails = run(client, timeout_seconds=0.001, poll_interval=0.001)
    assert result['status'] == 'FAILED'
    assert result['step'] == 'order_sysid'
    assert len(emails) == 1


@pytest.mark.parametrize('status', [56, 57])
def test_filled_or_rejected(status):
    client = FakeClient([{'broker_orders': [{'order_sysid': 'id', 'status': status}]}])
    result, emails = run(client)
    assert result['status'] == 'FAILED'
    assert 'cancel' not in client.calls
    assert len(emails) == 1


def test_reconcile_required():
    client = FakeClient([{'state': 'RECONCILE_REQUIRED'}])
    result, emails = run(client)
    assert result['status'] == 'FAILED'
    assert len(emails) == 1


def test_dry_run_never_submits_or_alerts():
    client = FakeClient()
    result, emails = run(client, dry_run=True)
    assert result['status'] == 'DRY_RUN_OK'
    assert client.calls == ['health', 'assets']
    assert not emails


def test_cli_dry_run(monkeypatch, capsys):
    monkeypatch.setattr(cli, 'QMTClient', lambda **kwargs: FakeClient())
    assert cli.main(['qmt-probe', '--dry-run']) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['contract'] == 1
    assert result['status'] == 'ok'
    assert result['probe_status'] == 'DRY_RUN_OK'


@pytest.mark.parametrize(('probe_status', 'status', 'exit_code'), [
    ('OK', 'ok', 0), ('FAILED', 'failed', 1),
])
def test_cli_probe_contract(monkeypatch, capsys, probe_status, status, exit_code):
    monkeypatch.setattr(cli, 'run_qmt_probe', lambda *args, **kwargs: {'status': probe_status, 'step': 'health'})
    assert cli.main(['qmt-probe']) == exit_code
    result = json.loads(capsys.readouterr().out)
    assert result == {'contract': 1, 'status': status, 'probe_status': probe_status, 'step': 'health'}
