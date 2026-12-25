"""Read-only gateway smoke commands and explicit opt-in test submission."""
import argparse
import json
import sys
import time as elapsed_time
from dataclasses import asdict
from datetime import datetime, time
from email.message import EmailMessage
from pathlib import Path
from ..strategy_engine.mailer import RECIPIENT, send_shadow_email

from .qmt_client import QMTClient, QMTError, validate_order_request
from .order_store import QMTStateStore
from .order_router import QMTExecutionRouter, intents_from_router_decision, resolve_price_mode
from .position_manager import ExecutionIntent, OrderPlan, build_order_plan
from .event_poller import QMTEventPoller
from .probe import run_qmt_probe


def _send_alert(reason):
    msg = EmailMessage()
    msg['To'] = RECIPIENT
    msg['Subject'] = '[Cobra告警] QMT execution'
    msg.set_content('QMT execution alert: ' + reason)
    try:
        send_shadow_email(msg)
    except Exception:
        pass


def _wait_for_sell_settlement(client, request_ids, *, timeout_seconds=30.0,
                              poll_interval=1.5, sleep_fn=elapsed_time.sleep,
                              monotonic_fn=elapsed_time.monotonic):
    pending = set(request_ids)
    deadline = monotonic_fn() + timeout_seconds
    while pending and monotonic_fn() < deadline:
        for request_id in tuple(pending):
            if monotonic_fn() >= deadline:
                break
            try:
                response = client.order_status(request_id)
                orders = response.get('broker_orders', [])
                if (isinstance(orders, list) and orders and
                        all(isinstance(order, dict) and str(order.get('status_code', order.get('status', ''))) in ('53', '54', '56', '57') for order in orders)):
                    pending.remove(request_id)
            except Exception:
                continue
        remaining = deadline - monotonic_fn()
        if pending and remaining > 0:
            sleep_fn(min(poll_interval, remaining))


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', help='persistent SQLite ledger (required for polling or live submission)')
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('health', 'positions', 'assets'):
        sub.add_parser(name)
    status = sub.add_parser('order-status')
    status.add_argument('--request-id', required=True)
    poll = sub.add_parser('poll-events')
    poll.add_argument('--wait', type=int, default=5)
    poll.add_argument('--max-batches', type=int, default=1)
    daemon = sub.add_parser('poll-daemon')
    daemon.add_argument('--wait', type=int, default=25)
    daemon.add_argument('--max-batches', type=int)
    daemon.add_argument('--alert-on-fail', action='store_true')
    probe = sub.add_parser('qmt-probe')
    probe.add_argument('--code', default='600157.SH')
    probe.add_argument('--qty', type=int, default=100)
    probe.add_argument('--price-mode', default='4')
    probe.add_argument('--timeout-seconds', type=float, default=60.0)
    probe.add_argument('--poll-interval', type=float, default=2.0)
    probe.add_argument('--alert-on-fail', action='store_true')
    probe.add_argument('--dry-run', action='store_true')
    probe.add_argument('--allow-any-time', action='store_true')
    submit = sub.add_parser('submit-test')
    submit.add_argument('--request-id', required=True)
    submit.add_argument('--code', required=True)
    submit.add_argument('--order-command', required=True)
    submit.add_argument('--live-send', action='store_true')
    route = sub.add_parser('route-dry-run')
    inputs = route.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--decision-json')
    inputs.add_argument('--intents-json')
    route.add_argument('--clock', required=True)
    strategy = sub.add_parser('route-from-strategy')
    strategy.add_argument('--shadow-root', default='/home/exedev/core-data/shadow_strategies')
    strategy.add_argument('--strategy', default='router_v2_0_sharp')
    strategy.add_argument('--trade-date')
    strategy.add_argument('--clock', required=True, choices=('09:24:20', '09:45:45', '09:48:30'))
    strategy.add_argument('--max-buys', type=int, default=3)
    strategy.add_argument('--live-arm', action='store_true')
    strategy.add_argument('--expected-account')
    strategy.add_argument('--wave', choices=('all', 'auction', 'intraday'), default='all')
    strategy.add_argument('--alert-on-fail', action='store_true')
    args = parser.parse_args(argv)
    if args.command == 'qmt-probe':
        class DeferredClient:
            def __init__(self):
                self.store = None
                self.client = None

            def health(self):
                if not args.dry_run and not args.db:
                    raise QMTError('persistent ledger required')
                self.store = QMTStateStore(args.db) if args.db else None
                self.client = QMTClient(store=self.store)
                return self.client.health()

            def __getattr__(self, name):
                return getattr(self.client, name)

        client = DeferredClient()
        try:
            result = run_qmt_probe(client, code=args.code, qty=args.qty, price_mode=args.price_mode,
                timeout_seconds=args.timeout_seconds, poll_interval=args.poll_interval,
                alert_on_fail=args.alert_on_fail, dry_run=args.dry_run, allow_any_time=args.allow_any_time)
            probe_status = result['status']
            ok = probe_status in ('OK', 'DRY_RUN_OK')
            print(json.dumps({**result, 'contract': 1, 'probe_status': probe_status,
                              'status': 'ok' if ok else 'failed'}, ensure_ascii=False))
            return 0 if ok else 1
        finally:
            if client.store is not None:
                client.store.close()
    if (args.command in ('poll-events', 'poll-daemon', 'route-dry-run') or args.command == 'submit-test' and args.live_send) and not args.db:
        parser.error('--db is required for polling or live submission')
    if args.command == 'poll-events' and args.max_batches < 1:
        parser.error('--max-batches must be positive')
    if args.command == 'poll-daemon' and args.max_batches is not None and args.max_batches < 1:
        parser.error('--max-batches must be positive')
    if args.command == 'route-from-strategy' and args.live_arm and (not args.db or not args.expected_account):
        if args.alert_on_fail:
            _send_alert('live submission failed')
        print(json.dumps({'contract': 1, 'status': 'failed', 'detail': 'live submission requires db and expected account'}))
        return 1
    try:
        if args.command == 'route-from-strategy':
            if Path(args.strategy).name != args.strategy or args.strategy in ('.', '..'):
                if args.live_arm:
                    raise QMTError('invalid strategy name')
                parser.error('invalid strategy name')
            suffix = '.auction.jsonl' if args.wave == 'auction' else '.jsonl'
            with (Path(args.shadow_root) / (args.strategy + suffix)).open(encoding='utf-8') as f:
                decisions = [json.loads(line) for line in f if line.strip()]
            matches = [d for d in decisions if args.trade_date is None or d.get('trade_date') == args.trade_date]
            if not matches:
                if args.live_arm:
                    raise QMTError('no matching strategy decision')
                parser.error('no matching strategy decision')
            decision = matches[-1]
            date = datetime.strptime(decision['trade_date'], '%Y-%m-%d').date()
            if args.live_arm and date != datetime.now().date():
                raise QMTError('live submission requires today’s strategy decision')
            clock = datetime.combine(date, time.fromisoformat(args.clock))
            mode = resolve_price_mode(clock)
            hints = {}
            for item in [*((decision.get('selection') or {}).get('picks') or []), *((decision.get('execution') or {}).get('trades') or [])]:
                if isinstance(item, dict) and item.get('symbol') and item.get('price') is not None:
                    hints[item['symbol']] = item['price']
            store = QMTStateStore(args.db or ':memory:')
            try:
                client = QMTClient(store=store)
                intents = intents_from_router_decision(decision, wave=args.wave)
                positions, assets = client.positions(), client.assets()
                options = dict(price_mode_buy=mode, price_mode_sell=mode, max_buys_per_day=args.max_buys, price_hints=hints)
                router = QMTExecutionRouter(client, store, expected_account=args.expected_account)
                execute_options = dict(trade_date=date.isoformat(), clock_tag=clock.strftime('%H%M%S'), live_arm=args.live_arm, now=clock if not args.live_arm else None)
                sells = [intent for intent in intents if intent.side == 'SELL']
                buys = [intent for intent in intents if intent.side == 'BUY']
                if args.live_arm and sells and buys:
                    sell_plan = build_order_plan(sells, positions, assets, **options)
                    sell_preview = router.execute_plan(sell_plan, **execute_options)
                    if sell_plan.sell_orders:
                        _wait_for_sell_settlement(client, [payload['request_id'] for payload in sell_preview['payloads']])
                    positions, assets = client.positions(), client.assets()
                    buy_plan = build_order_plan(buys, positions, assets, **options)
                    buy_preview = router.execute_plan(buy_plan, **execute_options)
                    plan = OrderPlan(sell_orders=sell_plan.sell_orders, buy_baskets=buy_plan.buy_baskets,
                                     skipped=sell_plan.skipped + buy_plan.skipped, summary=buy_plan.summary)
                    preview = {'dry_run': False, 'payloads': sell_preview['payloads'] + buy_preview['payloads'],
                               'responses': sell_preview['responses'] + buy_preview['responses']}
                else:
                    plan = build_order_plan(intents, positions, assets, **options)
                    preview = router.execute_plan(plan, **execute_options)
                print(json.dumps({'plan': asdict(plan), **preview, 'contract': 1, 'status': 'ok'}, ensure_ascii=False))
            finally:
                store.close()
            return 0
        if args.command == 'route-dry-run':
            with open(args.decision_json or args.intents_json, encoding='utf-8') as f:
                source = json.load(f)
            intents = intents_from_router_decision(source) if args.decision_json else [ExecutionIntent(**item) for item in source]
            clock = datetime.combine(datetime.now().date(), time.fromisoformat(args.clock))
            mode = resolve_price_mode(clock)
            store = QMTStateStore(args.db)
            try:
                client = QMTClient(store=store)
                plan = build_order_plan(intents, client.positions(), client.assets(), price_mode_buy=mode, price_mode_sell=mode)
                preview = QMTExecutionRouter(client, store).execute_plan(plan, trade_date=clock.date().isoformat(), clock_tag=clock.strftime('%H%M%S'), now=clock)
                print(json.dumps({'plan': asdict(plan), **preview}, ensure_ascii=False))
            finally:
                store.close()
            return 0
        if args.command == 'submit-test':
            orders = [{'code': args.code, 'command': args.order_command}]
            payload = validate_order_request(args.request_id, orders)
            if not args.live_send:
                print(json.dumps({'dry_run': True, 'payload': payload}, ensure_ascii=False))
                return 0
        store = QMTStateStore(args.db) if args.db and args.command in ('poll-events', 'poll-daemon', 'submit-test') else None
        try:
            client = QMTClient(store=store)
            if args.command == 'submit-test':
                result = client.submit_order(args.request_id, orders)
            elif args.command == 'order-status':
                result = client.order_status(args.request_id)
            elif args.command == 'poll-events':
                result = [client.poll(wait=args.wait) for _ in range(args.max_batches)]
            elif args.command == 'poll-daemon':
                QMTEventPoller(client, store, wait_seconds=args.wait).run_forever(max_batches=args.max_batches, alert_on_fail=args.alert_on_fail, on_alert=_send_alert)
                return 0
            else:
                result = getattr(client, args.command)()
            print(json.dumps(result, ensure_ascii=False))
        finally:
            if store is not None:
                store.close()
        return 0
    except Exception as exc:
        if args.command == 'route-from-strategy' and args.live_arm and args.alert_on_fail:
            _send_alert('live submission failed')
        if args.command == 'route-from-strategy' and args.live_arm:
            print(json.dumps({'contract': 1, 'status': 'failed', 'detail': f'{type(exc).__name__}: execution failed'}))
        if not isinstance(exc, QMTError) and not (args.command == 'route-from-strategy' and args.live_arm):
            raise
        print(f'{type(exc).__name__}: execution failed', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
