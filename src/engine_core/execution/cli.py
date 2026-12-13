"""Read-only gateway smoke commands and explicit opt-in test submission."""
import argparse
import json
import sys

from .qmt_client import QMTClient, QMTError, validate_order_request
from .order_store import QMTStateStore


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
    submit = sub.add_parser('submit-test')
    submit.add_argument('--request-id', required=True)
    submit.add_argument('--code', required=True)
    submit.add_argument('--order-command', required=True)
    submit.add_argument('--live-send', action='store_true')
    args = parser.parse_args(argv)
    if (args.command == 'poll-events' or args.command == 'submit-test' and args.live_send) and not args.db:
        parser.error('--db is required for polling or live submission')
    if args.command == 'poll-events' and args.max_batches < 1:
        parser.error('--max-batches must be positive')
    try:
        if args.command == 'submit-test':
            orders = [{'code': args.code, 'command': args.order_command}]
            payload = validate_order_request(args.request_id, orders)
            if not args.live_send:
                print(json.dumps({'dry_run': True, 'payload': payload}, ensure_ascii=False))
                return 0
        store = QMTStateStore(args.db) if args.db and (args.command == 'poll-events' or args.command == 'submit-test') else None
        try:
            client = QMTClient(store=store)
            if args.command == 'submit-test':
                result = client.submit_order(args.request_id, orders)
            elif args.command == 'order-status':
                result = client.order_status(args.request_id)
            elif args.command == 'poll-events':
                result = [client.poll(wait=args.wait) for _ in range(args.max_batches)]
            else:
                result = getattr(client, args.command)()
            print(json.dumps(result, ensure_ascii=False))
        finally:
            if store is not None:
                store.close()
        return 0
    except QMTError as exc:
        print(f'{type(exc).__name__}: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
