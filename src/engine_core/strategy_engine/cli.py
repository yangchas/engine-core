"""Read-only research and local shadow command-line interface."""
import argparse
import contextlib
import json
import math
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from .adapters import load_dataset, extract_regime_history, load_backtest_snapshots, load_live_shadow_snapshot, update_macro_regime_history, load_live_c6_preopen_inputs, load_live_auction_preopen_inputs, load_live_v1_open_inputs, load_live_tld_0924_inputs, load_eod_tld_watch_summary, load_live_lkl_0924_inputs, load_eod_lkl_watch_summary
from .engine import RegimeHistoryStore, StrategyEngine, all_strategy_specs, default_strategy_specs, resolve_strategy_specs, load_strategies_config, resolve_unified_config, resolve_router_configs, is_strategy_email_enabled, strategy_run_mode, resolve_drain_strategy_specs, has_open_positions, state_traded_on, load_tld_trauma_store, save_tld_trauma_store
from .ledger import SingleAccountLedger
from .unified_portfolio import B1, C6, DT, UNIFIED_PORTFOLIO_NAME, ALL_PORTFOLIO_NAMES, ROUTER_PORTFOLIO_NAMES, ROUTER_V2_0_NAME, UnifiedPortfolioConfig, run_unified_intraday, run_router_intraday, run_router_v2_intraday, build_router_v2_auction_0924_decision
from .mailer import build_intraday_shadow_email, build_eod_shadow_email, build_daily_summary_payload, render_daily_summary_md, send_shadow_email, build_c6_preopen_email, build_auction_preopen_email, build_v1_open_email, build_tld_0924_email, build_lkl_0924_email
from dataclasses import asdict
from .market_history import run_market_history_sync, load_preopen_market_history, write_preopen_market_history_artifact
from .market_evolution import latest_evolution_summary, update_market_evolution_history


def _record_market_evolution_safe(td_config, out_path, trade_date, *, intraday_only):
    if not td_config or not Path(str(td_config)).exists():
        return None
    try:
        return update_market_evolution_history(td_config, out_path, trade_date, intraday_only=intraday_only)
    except Exception as exc:
        print(f'[evolution_warn] {trade_date} intraday_only={intraday_only}: {type(exc).__name__}: {exc}', file=sys.stderr)
        return None


def _simulate(snapshots, spec, cost, omit=None):
    ledger = SingleAccountLedger(cost_bps=cost)
    history, batches, batch_dates = [], {}, {}
    signals = buys = 0
    invested = []
    for index, snapshot in enumerate(snapshots):
        settlement = index == len(snapshots)-1
        regime = spec.regime.detect(snapshot, history)
        selection = spec.selector.select(snapshot)
        # All strategies use the same ten-session warmup and settlement is exit-only.
        active = index >= 10 and not settlement
        if active and regime.target_exposure > 0:
            signals += 1
        from dataclasses import replace
        buy_quotes = getattr(snapshot, spec.buy_quotes_attr) or snapshot.quotes_0945
        sell_quotes = getattr(snapshot, spec.sell_quotes_attr)
        if sell_quotes is None:
            sell_quotes = snapshot.quotes_0945
        policy_snapshot = replace(snapshot, quotes_0945=sell_quotes)
        intents = spec.policy.plan(policy_snapshot, regime, selection, ledger.positions)
        if not active or snapshot.trade_date == omit:
            intents = tuple(i for i in intents if i.side == 'SELL')
        result = ledger.execute_intraday(snapshot.trade_date, intents, snapshot.quotes_0945, buy_quotes=buy_quotes, sell_quotes=sell_quotes, buy_before_sell=spec.buy_before_sell)
        bought = False
        for trade in result['trades']:
            batch = trade['batch_id']
            if trade['side'] == 'BUY':
                bought = True
                batch_dates[batch] = snapshot.trade_date
                batches[batch] = -trade['qty']*trade['price']-trade['fee']
            else:
                batches[batch] += trade['qty']*trade['price']-trade['fee']
        buys += int(bought)
        if snapshot.eod_close is None:
            raise ValueError('backtest snapshot missing EOD closes')
        for pos in ledger.positions:
            close = snapshot.eod_close.get(pos.symbol)
            if not isinstance(close, (int, float)) or close <= 0:
                raise ValueError(f'missing EOD close {snapshot.trade_date} {pos.symbol}')
        mark = ledger.mark_eod(snapshot.trade_date, snapshot.eod_close)
        if active or settlement:
            invested.append((mark['equity']-mark['cash'])/mark['equity'])
        if not settlement:
            history.append({**snapshot.regime_raw, 'trade_date': snapshot.trade_date, 'time': '09:45'})
    for pos in ledger.positions:
        batches[pos.batch_id] += pos.qty * snapshots[-1].eod_close[pos.symbol]
    by_day = {}
    for batch, pnl in batches.items():
        day = batch_dates[batch]
        by_day[day] = by_day.get(day, 0) + pnl
    best = max(by_day, key=by_day.get) if by_day else None
    return {'return': (ledger.nav[-1]['nav']-1)*100, 'mdd': ledger.max_drawdown*100,
            'buys': buys, 'signals': signals, 'invested': 100*sum(invested)/len(invested) if invested else 0,
            'locks': ledger.sell_lockups, 'best': best}


def _write_json(path, value):
    temp = path.with_suffix(path.suffix+'.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)+'\n', encoding='utf-8')
    temp.replace(path)


def _router_auction_0924(args, trade_date):
    root = Path(args.shadow_dir)
    config = resolve_router_configs(load_strategies_config(root / 'strategies.json'))[ROUTER_V2_0_NAME]
    lkl = load_live_lkl_0924_inputs(trade_date, args.td_config, root, args.stock_static, require_email=False)
    tld = load_live_tld_0924_inputs(trade_date, args.td_config, root, args.stock_static, require_email=False)
    decision = build_router_v2_auction_0924_decision(trade_date, config, lkl, tld)
    path = root / (ROUTER_V2_0_NAME + '.auction.jsonl')
    rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()] if path.exists() else []
    rows = [row for row in rows if row.get('trade_date') != trade_date] + [decision]
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(''.join(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n' for row in rows), encoding='utf-8')
    temp.replace(path)
    return {'contract': 1, 'status': 'ok', 'artifacts': [str(path)], 'detail': 'router auction completed', 'email_status': 'skipped'}


def _advance_tld_trauma_shadow(root, snapshot, spec):
    from dataclasses import replace
    from .regime import evaluate_tld_trauma_state
    saved = load_tld_trauma_store(root)
    last_day = saved.get('last_trade_date', '')
    if last_day > snapshot.trade_date:
        raise ValueError('trauma shadow runs must be chronological')
    if last_day == snapshot.trade_date:
        return
    ledger = SingleAccountLedger.from_dict(saved['ledger']) if saved.get('ledger') else SingleAccountLedger(1_000_000.0, cost_bps=40.0)
    positions = {p.batch_id: p for p in ledger.positions}
    meta = {**(snapshot.tld_meta or {}), 'trauma_state': 'ON'}
    decision = StrategyEngine(spec, ledger).run_intraday(replace(snapshot, tld_meta=meta))
    grouped = {}
    for trade in decision['execution']['trades']:
        if trade['side'] != 'SELL':
            continue
        pos = positions[trade['batch_id']]
        cost = pos.qty * pos.cost_basis * (1 + ledger.cost_bps / 20000)
        totals = grouped.setdefault(pos.buy_date, [0.0, 0.0])
        totals[0] += cost
        totals[1] += trade['qty'] * trade['price'] - trade['fee']
    events = {(e['entry_date'], e['exit_date']): e for e in saved.get('events', [])}
    for entry_date, (cost, proceeds) in grouped.items():
        events[(entry_date, snapshot.trade_date)] = {'entry_date': entry_date, 'exit_date': snapshot.trade_date,
                                                       'day_ret_pct': 100 * (proceeds / cost - 1)}
    ordered = sorted(events.values(), key=lambda e: (e['exit_date'], e['entry_date']))
    state, _ = evaluate_tld_trauma_state(ordered, snapshot.trade_date, include_trade_date=True)
    save_tld_trauma_store(root, {'events': ordered, 'state': state, 'ledger': ledger.to_dict(),
                                 'last_trade_date': snapshot.trade_date})


def _shadow_runtime_plan(root, trade_date=None):
    cfg_path = root / 'strategies.json'
    cfg = load_strategies_config(cfg_path)
    specs = resolve_strategy_specs(cfg_path)
    drain_specs = resolve_drain_strategy_specs(cfg_path, root, trade_date)
    unified_on, unified_cfg, active_pillars = resolve_unified_config(cfg, {s.name for s in specs})
    if unified_on and active_pillars:
        unified_mode = 'on'
    elif strategy_run_mode(UNIFIED_PORTFOLIO_NAME, cfg) == 'drain' and (has_open_positions(root, UNIFIED_PORTFOLIO_NAME) or (trade_date and state_traded_on(root, UNIFIED_PORTFOLIO_NAME, trade_date))):
        unified_mode = 'drain'
    else:
        unified_mode = 'off'
    return cfg, specs, drain_specs, unified_mode, unified_cfg, active_pillars


def _router_runtime_entries(root, cfg, specs, trade_date=None):
    configs = resolve_router_configs(cfg, {s.name for s in specs})
    entries = {}
    for name in ROUTER_PORTFOLIO_NAMES:
        enabled, router_cfg, active = configs[name]
        if enabled and active:
            mode = 'on'
        elif strategy_run_mode(name, cfg) == 'drain' and (has_open_positions(root, name) or (trade_date and state_traded_on(root, name, trade_date))):
            mode = 'drain'
        else:
            mode = 'off'
        entries[name] = (mode, router_cfg, active)
    return entries


def _unified_portfolio_enabled(root):
    return _shadow_runtime_plan(root)[3] == 'on'


def _shadow_names(root, trade_date=None):
    cfg, specs, drain_specs, mode, _, _ = _shadow_runtime_plan(root, trade_date)
    routers = _router_runtime_entries(root, cfg, specs, trade_date)
    return [s.name for s in (*specs, *drain_specs)] + ([UNIFIED_PORTFOLIO_NAME] if mode != 'off' else []) + [name for name, (router_mode, _, _) in routers.items() if router_mode != 'off']


def _email_shadow_names(root, trade_date=None):
    cfg = load_strategies_config(root / 'strategies.json')
    return [name for name in _shadow_names(root, trade_date) if is_strategy_email_enabled(name, cfg, True, allow_drain=True)]


def _read_day_records(root, trade_date, suffix, names=None):
    records = {}
    for name in _shadow_names(root) if names is None else names:
        path = root / (name + suffix)
        if not path.exists():
            continue
        matches = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()
                   if line.strip() and json.loads(line).get('trade_date') == trade_date]
        if matches:
            records[name] = matches[-1]
    return records


def _latest_macro_record(root, trade_date):
    path = root / 'macro_regime_history.jsonl'
    if not path.exists():
        return None
    found = None
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        if item.get('trade_date', '') <= trade_date:
            found = item
    return found


def _write_daily_summary(root, trade_date):
    email_names = _email_shadow_names(root, trade_date)
    intraday = _read_day_records(root, trade_date, '.jsonl', names=email_names)
    eod = _read_day_records(root, trade_date, '.eod.jsonl', names=email_names)
    macro = _latest_macro_record(root, trade_date)
    summary_dir = root / 'daily_summary'
    if not intraday and not eod and not (summary_dir / f'{trade_date}.json').exists():
        return None
    summary_dir.mkdir(parents=True, exist_ok=True)
    _write_json(summary_dir / f'{trade_date}.json', build_daily_summary_payload(trade_date, intraday, eod, macro))
    path = summary_dir / f'{trade_date}.md'
    temp = summary_dir / f'{trade_date}.md.tmp'
    temp.write_text(render_daily_summary_md(trade_date, intraday or None, eod or None, macro), encoding='utf-8')
    temp.replace(path)
    return path


def _send_from_logs(root, args, *, intraday):
    stock_static = getattr(args, 'stock_static', None)
    records = {}
    for name in _email_shadow_names(root, args.trade_date):
        path = root / (name + ('.jsonl' if intraday else '.eod.jsonl'))
        if not path.exists() and not intraday:
            continue
        matches = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()
                   if line.strip() and json.loads(line).get('trade_date') == args.trade_date]
        if not matches:
            raise ValueError(f'missing shadow record: {name} {args.trade_date}')
        records[name] = matches[-1]
    if not records:
        return None
    if not intraday and 'tld_auction_lift' in records and strategy_run_mode('tld_auction_lift', load_strategies_config(root / 'strategies.json')) == 'on':
        records['tld_auction_lift']['eod_tld_watch'] = load_eod_tld_watch_summary(args.trade_date, args.td_config, root, stock_static)
    if not intraday:
        config = load_strategies_config(root / 'strategies.json')
        for name in ('lkl_space_dragon', 'lkl_first_break_rebound', 'cyb_20cm_space_1b'):
            if name in records and strategy_run_mode(name, config) == 'on':
                records[name]['eod_lkl_watch'] = load_eod_lkl_watch_summary(args.trade_date, args.td_config, root, stock_static)
                break
    builder = build_intraday_shadow_email if intraday else build_eod_shadow_email
    options = {'recipients': [x.strip() for x in args.email_to.split(',')]}
    if args.subject_prefix is not None:
        options['subject_prefix'] = args.subject_prefix
    if intraday:
        try:
            summary = latest_evolution_summary(root / 'market_evolution_history.jsonl', args.trade_date)
            if summary is not None:
                options['evolution_summary'] = summary
        except Exception:
            pass
    if not intraday:
        options['shadow_dir'] = root
        intraday_decisions = _read_day_records(root, args.trade_date, '.jsonl', names=_email_shadow_names(root, args.trade_date))
        if intraday_decisions:
            options['intraday_decisions'] = intraday_decisions
        macro_record = _latest_macro_record(root, args.trade_date)
        if macro_record:
            options['macro_record'] = macro_record
    receipt = send_shadow_email(builder(args.trade_date, records, **options))
    return asdict(receipt)


def _c6_preopen(args, trade_date):
    cfg = load_strategies_config(Path(args.shadow_dir) / 'strategies.json')
    if not is_strategy_email_enabled(C6, cfg, True):
        return {'contract': 1, 'status': 'ok', 'artifacts': [], 'detail': 'c6_preopen disabled', 'email_status': 'skipped'}
    payload = load_live_c6_preopen_inputs(trade_date, args.td_config, args.shadow_dir, args.stock_static)
    response = {'contract': 1, 'status': 'ok', 'artifacts': [], **payload}
    if payload.get('email_enabled') is False:
        response.update(detail='c6_preopen disabled', email_status='skipped')
        return response
    if not payload['is_ice']:
        response.update(detail='skipped_non_ice', email_status='skipped')
        return response
    if not args.email_to:
        raise ValueError('email recipient required for ICE day')
    options = {'recipients': [x.strip() for x in args.email_to.split(',')]}
    if args.subject_prefix is not None:
        options['subject_prefix'] = args.subject_prefix
    receipt = send_shadow_email(build_c6_preopen_email(trade_date, payload, **options))
    response.update(detail='c6_preopen completed', email_status=receipt.status, email_receipt=asdict(receipt))
    return response


def _warm_plate_members_cache(td_config, trade_date):
    try:
        if not td_config or not Path(str(td_config)).exists():
            return
        from engine_core.sentiment_review.adapters.td_reader import TDReader
        TDReader(config=td_config).read_members(f'{trade_date}T09:26:00+08:00', False)
    except Exception:
        pass


def _auction_preopen(args, trade_date):
    payload = load_live_auction_preopen_inputs(trade_date, args.td_config, args.shadow_dir, args.stock_static)
    response = {'contract': 1, 'status': 'ok', 'artifacts': [], **payload}
    email_strategies = [s for s in payload.get('strategies') or [] if s.get('email_enabled', True)]
    if not email_strategies and payload.get('unified_only_mail'):
        email_strategies = [s for s in payload.get('strategies') or [] if s.get('unified_pillar')]
    need_warm = any('plate_members' in s.data_needs for s in resolve_strategy_specs(Path(args.shadow_dir) / 'strategies.json'))
    if not email_strategies:
        if need_warm:
            _warm_plate_members_cache(args.td_config, trade_date)
        response.update(detail='auction_preopen skipped (no enabled 09:26 email strategies)', email_status='skipped')
        return response
    payload['strategies'] = email_strategies
    payload['total_picks'] = sum(len(s.get('picks') or []) for s in email_strategies)
    if not args.email_to:
        response.update(detail='auction_preopen completed (no email)', email_status='skipped')
        return response
    options = {'recipients': [x.strip() for x in args.email_to.split(',')]}
    if args.subject_prefix is not None:
        options['subject_prefix'] = args.subject_prefix
    receipt = send_shadow_email(build_auction_preopen_email(trade_date, payload, **options))
    response.update(detail=f"auction_preopen completed ({payload['total_picks']} picks)", email_status=receipt.status, email_receipt=asdict(receipt))
    if need_warm:
        _warm_plate_members_cache(args.td_config, trade_date)
    return response


def _v1_open(args, trade_date):
    payload = load_live_v1_open_inputs(trade_date, args.td_config, args.shadow_dir, args.stock_static)
    response = {'contract': 1, 'artifacts': [], **payload, 'status': 'ok'}
    if payload.get('v1_enabled') is False or payload.get('email_enabled') is False:
        response.update(detail='v1_open disabled (v1_h3_cont_2m retired)', email_status='skipped')
        return response
    if not args.email_to:
        response.update(detail='v1_open completed (no email)', email_status='skipped')
        return response
    options = {'recipients': [x.strip() for x in args.email_to.split(',')]}
    if args.subject_prefix is not None:
        options['subject_prefix'] = args.subject_prefix
    receipt = send_shadow_email(build_v1_open_email(trade_date, payload, **options))
    response.update(detail=f"v1_open completed ({payload['total_picks']} picks)", email_status=receipt.status, email_receipt=asdict(receipt))
    return response


def _tld_auction_0924(args, trade_date):
    payload = load_live_tld_0924_inputs(trade_date, args.td_config, args.shadow_dir, args.stock_static)
    response = {'contract': 1, 'artifacts': [], **payload, 'status': 'ok'}
    if not payload.get('enabled') or not payload.get('email_enabled'):
        response.update(detail='tld_auction_0924 disabled', email_status='skipped')
    elif not payload.get('gate_open'):
        reason = payload.get('gate_block_reason') or 'gate_unavailable'
        if reason == 'pool_overflow':
            reason += f": {payload['pool_count']}>{payload['pool_cap']}"
        response.update(detail=f'tld_auction_0924 skipped ({reason})', email_status='skipped')
    elif not payload.get('picks'):
        response.update(detail='tld_auction_0924 skipped (0 picks)', email_status='skipped')
    elif getattr(args, 'no_email', False) or not args.email_to:
        response.update(detail='tld_auction_0924 completed (no email)', email_status='skipped')
    else:
        options = {'recipients': [x.strip() for x in args.email_to.split(',')]}
        if args.subject_prefix is not None:
            options['subject_prefix'] = args.subject_prefix
        receipt = send_shadow_email(build_tld_0924_email(trade_date, payload, **options))
        response.update(detail=f"tld_auction_0924 completed ({len(payload['picks'])} picks)",
                        email_status=receipt.status, email_receipt=asdict(receipt))
    return response


def _lkl_auction_0924(args, trade_date):
    payload = load_live_lkl_0924_inputs(trade_date, args.td_config, args.shadow_dir, args.stock_static)
    response = {'contract': 1, 'artifacts': [], **payload, 'status': 'ok'}
    actionable = any(p.get('picks') for p in payload.get('pillars', {}).values()) or any(row.get('sealed') is not True for row in payload.get('space_held_status', []))
    if not payload.get('enabled') or not actionable or getattr(args, 'no_email', False) or not args.email_to:
        response.update(detail='龙空龙竞价无推送', email_status='skipped')
    else:
        options = {'recipients': [x.strip() for x in args.email_to.split(',')]}
        if args.subject_prefix is not None:
            options['subject_prefix'] = args.subject_prefix
        receipt = send_shadow_email(build_lkl_0924_email(trade_date, payload, **options))
        response.update(detail='龙空龙竞价推送完成', email_status=receipt.status, email_receipt=asdict(receipt))
    return response


def _preopen_market_history(args, trade_date):
    sync = run_market_history_sync(verify_only=args.verify_only) if args.sync or args.verify_only else None
    snapshot = load_preopen_market_history(trade_date, args.td_config)
    path = write_preopen_market_history_artifact(snapshot, args.out_dir)
    detail = {'snapshot': snapshot}
    if sync is not None:
        detail['sync'] = sync
    return {'contract': 1, 'status': 'ok', 'retryable': False, 'artifacts': [str(path)], 'detail': detail}


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -m engine_core.strategy_engine')
    sub = parser.add_subparsers(dest='command', required=True)
    ctl = sub.add_parser('strategy-ctl')
    ctl.add_argument('--shadow-dir', default='/home/exedev/core-data/shadow_strategies')
    ctl.add_argument('--strategy')
    ctl.add_argument('--mode', choices=('on', 'off', 'drain'))
    ctl.add_argument('--email', choices=('on', 'off'))
    ctl.add_argument('--router-pillar', choices=('add', 'remove'))
    ctl.add_argument('--max-exposure')
    ctl.add_argument('--param', action='append', default=[])
    ctl.add_argument('--force', action='store_true')
    ctl.add_argument('--show', action='store_true')
    seed = sub.add_parser('seed-history')
    seed.add_argument('--dataset', required=True)
    seed.add_argument('--out', required=True)
    macro = sub.add_parser('seed-macro-history')
    macro.add_argument('--td-config', required=True)
    macro.add_argument('--out', required=True)
    macro.add_argument('--start', default='2026-05-12')
    macro.add_argument('--end', required=True)
    evolution = sub.add_parser('sync-evolution-history')
    evolution.add_argument('--td-config', required=True)
    evolution.add_argument('--out', required=True)
    evolution.add_argument('--trade-date')
    evolution.add_argument('--sync-all', action='store_true')
    evolution.add_argument('--force', action='store_true')
    back = sub.add_parser('backtest', aliases=['simulate'])
    back.add_argument('--dataset', required=True)
    back.add_argument('--td-config', required=True)
    back.add_argument('--kaipan-cache', required=True)
    back.add_argument('--stock-static')
    back.add_argument('--cost-bps', default='20,50')
    back.add_argument('--cache-dir')
    back.add_argument('--strategies', default='default')
    shadow = sub.add_parser('shadow-run')
    shadow.add_argument('--trade-date', required=True)
    shadow.add_argument('--td-config', required=True)
    shadow.add_argument('--kaipan-cache')
    shadow.add_argument('--stock-static')
    shadow.add_argument('--shadow-dir', required=True)
    eod = sub.add_parser('shadow-eod')
    eod.add_argument('--trade-date', required=True)
    eod.add_argument('--td-config', required=True)
    eod.add_argument('--shadow-dir', required=True)
    eod.add_argument('--stock-static')
    guardian = sub.add_parser('guardian-run')
    guardian.add_argument('--mode', required=True, choices=('intraday', 'eod', 'c6-preopen', 'auction-preopen', 'v1-open', 'tld-auction-0924', 'lkl-auction-0924', 'router-auction-0924', 'preopen-market-history'))
    guardian.add_argument('--td-config', required=True)
    guardian.add_argument('--shadow-dir')
    guardian.add_argument('--trade-date')
    guardian.add_argument('--stock-static')
    preopen = sub.add_parser('c6-preopen')
    preopen.add_argument('--trade-date', required=True)
    preopen.add_argument('--td-config', required=True)
    preopen.add_argument('--shadow-dir', required=True)
    preopen.add_argument('--stock-static')
    auc_preopen = sub.add_parser('auction-preopen')
    auc_preopen.add_argument('--trade-date', required=True)
    auc_preopen.add_argument('--td-config', required=True)
    auc_preopen.add_argument('--shadow-dir', required=True)
    auc_preopen.add_argument('--stock-static')
    v1_open = sub.add_parser('v1-open')
    v1_open.add_argument('--trade-date', required=True)
    v1_open.add_argument('--td-config', required=True)
    v1_open.add_argument('--shadow-dir', required=True)
    v1_open.add_argument('--stock-static')
    tld = sub.add_parser('tld-auction-0924')
    tld.add_argument('--trade-date', required=True)
    tld.add_argument('--td-config', required=True)
    tld.add_argument('--shadow-dir', required=True)
    tld.add_argument('--stock-static')
    lkl = sub.add_parser('lkl-auction-0924')
    lkl.add_argument('--trade-date', required=True)
    lkl.add_argument('--td-config', required=True)
    lkl.add_argument('--shadow-dir', required=True)
    lkl.add_argument('--stock-static')
    auction_router = sub.add_parser('router-auction-0924')
    auction_router.add_argument('--trade-date', required=True)
    auction_router.add_argument('--td-config', required=True)
    auction_router.add_argument('--shadow-dir', required=True)
    auction_router.add_argument('--stock-static')
    for command_parser in (guardian, tld, lkl):
        command_parser.add_argument('--no-email', action='store_true')
    market = sub.add_parser('preopen-market-history')
    market.add_argument('--trade-date', required=True)
    market.add_argument('--td-config', required=True)
    for command_parser in (market, guardian):
        command_parser.add_argument('--out-dir', default='/home/exedev/core-data/shadow_strategies/preopen_market_history')
        command_parser.add_argument('--sync', action='store_true')
        command_parser.add_argument('--verify-only', action='store_true')
    for command_parser in (shadow, eod, guardian, preopen, auc_preopen, v1_open, tld, lkl):
        command_parser.add_argument('--email-to')
        command_parser.add_argument('--subject-prefix')
    args = parser.parse_args(argv)
    if args.command == 'strategy-ctl':
        root = Path(args.shadow_dir)
        path = root / 'strategies.json'
        if not path.is_file():
            parser.error('strategies.json does not exist')
        cfg = load_strategies_config(path)
        changes = any((args.mode, args.email, args.router_pillar, args.max_exposure is not None, args.param))
        if args.show:
            if args.strategy or changes or args.force:
                parser.error('--show is read-only and cannot be combined with changes')
            pillars = cfg.get(ROUTER_V2_0_NAME, {}).get('pillars', [])
            print('strategy\tmode\temail\trouter-pillar\tmax-exposure')
            for name, entry in cfg.items():
                entry = entry if isinstance(entry, dict) else {}
                params = entry.get('params', {})
                value = entry.get('max_exposure', params.get('max_exposure') if isinstance(params, dict) else None)
                print(f"{name}\t{strategy_run_mode(name, cfg)}\t{entry.get('email', True)}\t{name in pillars}\t{value}")
            return 0
        if not args.strategy or args.strategy not in cfg or not changes:
            parser.error('select an existing --strategy and at least one change')
        name = args.strategy
        entry = cfg[name]
        if not isinstance(entry, dict):
            parser.error('strategy configuration must be an object')
        if args.mode == 'off' and not args.force and has_open_positions(root, name):
            parser.error('strategy has open positions; switch to drain first or use --force')
        if args.mode:
            entry.update(mode=args.mode, enabled=args.mode == 'on')
        if args.email:
            entry['email'] = args.email == 'on'
        if args.max_exposure is not None:
            try:
                value = None if args.max_exposure.lower() == 'none' else float(args.max_exposure)
                if value is not None and (not math.isfinite(value) or not 0 <= value <= 1):
                    raise ValueError()
            except ValueError:
                parser.error('max-exposure must be none or a finite number between 0 and 1')
            entry['max_exposure'] = value
        if args.param:
            params = entry.setdefault('params', {})
            if not isinstance(params, dict):
                parser.error('params must be an object')
            for pair in args.param:
                key, sep, raw = pair.partition('=')
                try:
                    value = float(raw)
                    if not sep or not key.isidentifier() or not math.isfinite(value) or value < 0 or (key == 'cost_bps' and value >= 20000) or (key != 'cost_bps' and value > 1):
                        raise ValueError()
                except ValueError:
                    parser.error('invalid numeric parameter: ' + pair)
                params[key] = value
        if args.router_pillar:
            from .unified_portfolio import RouterV2PortfolioConfig
            if name not in {spec.name for spec in all_strategy_specs()}:
                parser.error('router pillar must be a known strategy')
            router = cfg.setdefault(ROUTER_V2_0_NAME, {})
            pillars = router.setdefault('pillars', list(RouterV2PortfolioConfig().pillars))
            if not isinstance(pillars, list):
                parser.error('router pillars must be a list')
            if args.router_pillar == 'add' and name not in pillars:
                pillars.append(name)
            if args.router_pillar == 'remove':
                pillars[:] = [pillar for pillar in pillars if pillar != name]
        temp = path.with_suffix('.json.tmp')
        temp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        temp.replace(path)
        return 0
    if args.command == 'guardian-run':
        try:
            request = json.load(sys.stdin)
            trade_date = args.trade_date or request.get('trade_date') or request.get('date') or datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
            date.fromisoformat(trade_date)
            if args.mode == 'preopen-market-history':
                response = _preopen_market_history(args, trade_date)
                print(json.dumps(response, ensure_ascii=False, allow_nan=False))
                return 0
            if not args.shadow_dir:
                raise ValueError('--shadow-dir is required for this mode')
            if args.mode == 'router-auction-0924':
                print(json.dumps(_router_auction_0924(args, trade_date), ensure_ascii=False, allow_nan=False))
                return 0
            if args.mode == 'c6-preopen':
                response = _c6_preopen(args, trade_date)
                print(json.dumps(response, ensure_ascii=False, allow_nan=False))
                return 0
            if args.mode == 'auction-preopen':
                response = _auction_preopen(args, trade_date)
                print(json.dumps(response, ensure_ascii=False, allow_nan=False))
                return 0
            if args.mode == 'lkl-auction-0924':
                response = _lkl_auction_0924(args, trade_date)
                print(json.dumps(response, ensure_ascii=False, allow_nan=False))
                return 0
            if args.mode == 'tld-auction-0924':
                response = _tld_auction_0924(args, trade_date)
                print(json.dumps(response, ensure_ascii=False, allow_nan=False))
                return 0
            if args.mode == 'v1-open':
                response = _v1_open(args, trade_date)
                print(json.dumps(response, ensure_ascii=False, allow_nan=False))
                return 0
            command = ['shadow-run' if args.mode == 'intraday' else 'shadow-eod',
                       '--trade-date', trade_date, '--td-config', args.td_config, '--shadow-dir', args.shadow_dir]
            if args.stock_static:
                command += ['--stock-static', args.stock_static]
            if args.email_to:
                command += ['--email-to', args.email_to]
            if args.subject_prefix is not None:
                command += ['--subject-prefix', args.subject_prefix]
            with contextlib.redirect_stdout(sys.stderr):
                receipt = main(command)
            root = Path(args.shadow_dir)
            suffix = '.jsonl' if args.mode == 'intraday' else '.eod.jsonl'
            artifacts = [str(root / (name + suffix)) for name in _shadow_names(root)
                         if (root / (name + suffix)).exists()]
            response = {'contract': 1, 'status': 'ok', 'artifacts': artifacts,
                        'detail': f'{args.mode} completed for {trade_date}',
                        'email_status': receipt['status'] if receipt else 'skipped'}
            if receipt:
                response['email_receipt'] = receipt
            code = 0
        except Exception as exc:
            response = {'contract': 1, 'status': 'failed', 'error_code': 'SHADOW_ERROR',
                        'retryable': True, 'artifacts': [], 'detail': str(exc),
                        'email_status': 'error' if args.email_to else 'skipped'}
            if args.mode == 'preopen-market-history':
                response['detail'] = {'error': str(exc)}
            code = 1
        print(json.dumps(response, ensure_ascii=False, allow_nan=False))
        return code
    if args.command == 'preopen-market-history':
        try:
            response = _preopen_market_history(args, args.trade_date)
            code = 0
        except Exception as exc:
            response = {'contract': 1, 'status': 'failed', 'retryable': True, 'artifacts': [], 'detail': {'error': str(exc)}}
            code = 1
        print(json.dumps(response, ensure_ascii=False, allow_nan=False))
        return code
    if args.command == 'c6-preopen':
        try:
            response = _c6_preopen(args, args.trade_date)
            code = 0
        except Exception as exc:
            response = {'contract': 1, 'status': 'failed', 'retryable': True, 'artifacts': [], 'detail': str(exc)}
            code = 1
        print(json.dumps(response, ensure_ascii=False, allow_nan=False))
        return code
    if args.command == 'router-auction-0924':
        try:
            response = _router_auction_0924(args, args.trade_date)
            code = 0
        except Exception as exc:
            response = {'contract': 1, 'status': 'failed', 'retryable': True, 'artifacts': [], 'detail': str(exc)}
            code = 1
        print(json.dumps(response, ensure_ascii=False, allow_nan=False))
        return code
    if args.command == 'lkl-auction-0924':
        try:
            response = _lkl_auction_0924(args, args.trade_date)
            code = 0
        except Exception as exc:
            response = {'contract': 1, 'status': 'failed', 'retryable': True, 'artifacts': [], 'detail': str(exc)}
            code = 1
        print(json.dumps(response, ensure_ascii=False, allow_nan=False))
        return code
    if args.command == 'tld-auction-0924':
        try:
            response = _tld_auction_0924(args, args.trade_date)
            code = 0
        except Exception as exc:
            response = {'contract': 1, 'status': 'failed', 'retryable': True, 'artifacts': [], 'detail': str(exc)}
            code = 1
        print(json.dumps(response, ensure_ascii=False, allow_nan=False))
        return code
    if args.command == 'auction-preopen':
        try:
            response = _auction_preopen(args, args.trade_date)
            code = 0
        except Exception as exc:
            response = {'contract': 1, 'status': 'failed', 'retryable': True, 'artifacts': [], 'detail': str(exc)}
            code = 1
        print(json.dumps(response, ensure_ascii=False, allow_nan=False))
        return code
    if args.command == 'sync-evolution-history':
        result = update_market_evolution_history(args.td_config, args.out, args.trade_date, intraday_only=False, sync_all=args.sync_all, force=args.force)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return
    if args.command == 'seed-macro-history':
        records = update_macro_regime_history(args.td_config, args.out, args.start, args.end)
        print(f'Seeded {len(records)} macro history records')
        return
    if args.command == 'seed-history':
        records = extract_regime_history(load_dataset(args.dataset))
        # Replace the complete file only after validating all records.
        text = ''.join(json.dumps(r, ensure_ascii=False, allow_nan=False)+'\n' for r in records)
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix+'.tmp')
        temp.write_text(text, encoding='utf-8')
        temp.replace(path)
        print(f'Seeded {len(records)} history records')
        return
    if args.command == 'shadow-run':
        root = Path(args.shadow_dir)
        root.mkdir(parents=True, exist_ok=True)
        store = RegimeHistoryStore(root/'regime_history.jsonl')
        cfg, specs, drain_specs, unified_mode, unified_cfg, active_pillars = _shadow_runtime_plan(root, args.trade_date)
        router_entries = _router_runtime_entries(root, cfg, specs, args.trade_date)
        if not specs and not drain_specs and unified_mode == 'off' and all(mode == 'off' for mode, _, _ in router_entries.values()):
            _write_daily_summary(root, args.trade_date)
            return None
        snapshot = load_live_shadow_snapshot(args.trade_date, args.td_config, args.kaipan_cache, args.stock_static, shadow_dir=root)
        tld_spec = next((s for s in specs if s.name == 'tld_auction_lift'), None)
        if tld_spec:
            _advance_tld_trauma_shadow(root, snapshot, tld_spec)
        from .adapters import _read_names
        static_names = _read_names(args.stock_static)
        for spec in (*specs, *drain_specs):
            state = root/(spec.name+'.json')
            log = root/(spec.name+'.jsonl')
            saved = json.loads(state.read_text(encoding='utf-8')) if state.exists() else None
            if saved and saved['last_trade_date'] >= args.trade_date:
                if saved['last_trade_date'] == args.trade_date:
                    continue
                raise ValueError('shadow runs must be chronological')
            ledger = SingleAccountLedger.from_dict(saved['ledger']) if saved else SingleAccountLedger(cost_bps=spec.cost_bps)
            decision = StrategyEngine(spec, ledger, store).run_intraday(snapshot, drain_only=spec in drain_specs)
            relevant = {p.symbol for p in ledger.positions} | {t['symbol'] for t in decision['execution']['trades']}
            known_names = {s: static_names[s] for s in relevant if static_names.get(s)}
            decision['stock_names'] = {**known_names, **(saved or {}).get('stock_names', {}), **decision['stock_names']}
            decision['source_metadata'] = snapshot.source_metadata
            decision['regime_raw'] = snapshot.regime_raw
            decision['positions'] = ledger.to_dict()['positions']
            if spec.name == 'lkl_space_dragon':
                decision['positions'] = [{**p, 'held_prev_close_lu': bool((snapshot.lkl_meta or {}).get('held_prev_close_lu', {}).get(p.get('symbol')) is True)} for p in decision['positions']]
            lines = [l for l in log.read_text(encoding='utf-8').splitlines() if l.strip() and json.loads(l).get('trade_date') != args.trade_date] if log.exists() else []
            lines.append(json.dumps(decision, ensure_ascii=False, allow_nan=False))
            log.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            _write_json(state, {**(saved or {}), 'last_trade_date': args.trade_date, 'ledger': ledger.to_dict(), 'stock_names': decision['stock_names']})
            print(json.dumps({'strategy': spec.name, 'regime': decision['regime']['label'], 'trades': len(decision['execution']['trades'])}, ensure_ascii=False))
        if unified_mode in ('on', 'drain'):
            name = UNIFIED_PORTFOLIO_NAME
            state_path, log = root / (name + '.json'), root / (name + '.jsonl')
            saved = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else None
            if saved and saved['last_trade_date'] > args.trade_date:
                raise ValueError('shadow runs must be chronological')
            if not saved or saved['last_trade_date'] != args.trade_date:
                decisions = _read_day_records(root, args.trade_date, '.jsonl')
                decisions = {name: decisions[name] for name in active_pillars if name in decisions}
                ledger = SingleAccountLedger.from_dict(saved['ledger']) if saved else SingleAccountLedger(cost_bps=unified_cfg.cost_bps)
                decision, portfolio_state = run_unified_intraday(snapshot, decisions, ledger, (saved or {}).get('portfolio_state', {}), config=unified_cfg, drain_only=unified_mode == 'drain')
                relevant = {p.symbol for p in ledger.positions} | {t['symbol'] for t in decision['execution']['trades']}
                decision['stock_names'] = {**{s: static_names[s] for s in relevant if static_names.get(s)}, **(saved or {}).get('stock_names', {}), **decision['stock_names']}
                lines = [l for l in log.read_text(encoding='utf-8').splitlines() if l.strip() and json.loads(l).get('trade_date') != args.trade_date] if log.exists() else []
                lines.append(json.dumps(decision, ensure_ascii=False, allow_nan=False))
                temp_log = log.with_suffix(log.suffix + '.tmp')
                temp_log.write_text('\n'.join(lines) + '\n', encoding='utf-8')
                temp_log.replace(log)
                _write_json(state_path, {**(saved or {}), 'last_trade_date': args.trade_date, 'ledger': ledger.to_dict(), 'stock_names': decision['stock_names'], 'portfolio_state': portfolio_state})
                print(json.dumps({'strategy': name, 'regime': decision['regime']['label'], 'trades': len(decision['execution']['trades'])}, ensure_ascii=False))
        _record_market_evolution_safe(args.td_config, root / 'market_evolution_history.jsonl', args.trade_date, intraday_only=True)
        evolution_summary = latest_evolution_summary(root / 'market_evolution_history.jsonl', args.trade_date) if any(mode != 'off' for mode, _, _ in router_entries.values()) else None
        for name, (mode, router_cfg, active) in router_entries.items():
            if mode == 'off':
                continue
            state_path, log = root / (name + '.json'), root / (name + '.jsonl')
            saved = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else None
            if saved and saved['last_trade_date'] > args.trade_date:
                raise ValueError('shadow runs must be chronological')
            if saved and saved['last_trade_date'] == args.trade_date:
                continue
            decisions = _read_day_records(root, args.trade_date, '.jsonl', names=[s.name for s in (*specs, *drain_specs)])
            ledger = SingleAccountLedger.from_dict(saved['ledger']) if saved else SingleAccountLedger(cost_bps=router_cfg.cost_bps)
            if name == ROUTER_V2_0_NAME:
                decision, portfolio_state = run_router_v2_intraday(snapshot, decisions, ledger, (saved or {}).get('portfolio_state', {}), config=router_cfg, drain_only=mode == 'drain')
            else:
                decision, portfolio_state = run_router_intraday(snapshot, decisions, ledger, (saved or {}).get('portfolio_state', {}), config=router_cfg, evolution_summary=evolution_summary, drain_only=mode == 'drain')
            relevant = {p.symbol for p in ledger.positions} | {t['symbol'] for t in decision['execution']['trades']}
            decision['stock_names'] = {**{s: static_names[s] for s in relevant if static_names.get(s)}, **(saved or {}).get('stock_names', {}), **decision['stock_names']}
            lines = [l for l in log.read_text(encoding='utf-8').splitlines() if l.strip() and json.loads(l).get('trade_date') != args.trade_date] if log.exists() else []
            lines.append(json.dumps(decision, ensure_ascii=False, allow_nan=False))
            temp_log = log.with_suffix(log.suffix + '.tmp')
            temp_log.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            temp_log.replace(log)
            _write_json(state_path, {**(saved or {}), 'last_trade_date': args.trade_date, 'ledger': ledger.to_dict(), 'stock_names': decision['stock_names'], 'portfolio_state': portfolio_state})
            print(json.dumps({'strategy': name, 'regime': decision['regime']['label'], 'trades': len(decision['execution']['trades'])}, ensure_ascii=False))
        _write_daily_summary(root, args.trade_date)
        if args.email_to:
            return _send_from_logs(root, args, intraday=True)
        return
    if args.command == 'shadow-eod':
        from engine_core.sentiment_review.adapters.td_reader import TDReader
        date.fromisoformat(args.trade_date)
        root = Path(args.shadow_dir)
        if not _shadow_names(root, args.trade_date):
            cfg = load_strategies_config(root / 'strategies.json')
            if any(strategy_run_mode(name, cfg) == 'drain' for name in cfg):
                return None
        rows = TDReader(config=args.td_config).read('daily_kline', args.trade_date, args.trade_date)
        prices = {}
        for row in rows:
            symbol = str(row.get('symbol') or '')
            if symbol in prices:
                raise ValueError(f'duplicate daily bar: {args.trade_date} {symbol}')
            if symbol:
                prices[symbol] = row.get('close')
        for name in _shadow_names(root, args.trade_date):
            state = root / (name + '.json')
            if not state.exists():
                continue
            saved = json.loads(state.read_text(encoding='utf-8'))
            if saved.get('last_eod_date') == args.trade_date:
                continue
            if saved.get('last_eod_date', '') > args.trade_date or saved['last_trade_date'] > args.trade_date:
                raise ValueError('shadow marks must be chronological')
            ledger = SingleAccountLedger.from_dict(saved['ledger'])
            for pos in ledger.positions:
                price = prices.get(pos.symbol)
                if not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
                    raise ValueError(f'missing EOD close {args.trade_date} {pos.symbol}')
            mark = ledger.mark_eod(args.trade_date, prices)
            mark['strategy'] = name
            mark['positions'] = ledger.to_dict()['positions']
            mark['stock_names'] = saved.get('stock_names', {})
            eod_log = root / (name + '.eod.jsonl')
            lines = [l for l in eod_log.read_text(encoding='utf-8').splitlines() if l.strip() and json.loads(l).get('trade_date') != args.trade_date] if eod_log.exists() else []
            lines.append(json.dumps(mark, ensure_ascii=False, allow_nan=False))
            if name in ALL_PORTFOLIO_NAMES:
                temp_log = eod_log.with_suffix(eod_log.suffix + '.tmp')
                temp_log.write_text('\n'.join(lines) + '\n', encoding='utf-8')
                temp_log.replace(eod_log)
            else:
                eod_log.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            _write_json(state, {**saved, 'last_eod_date': args.trade_date, 'ledger': ledger.to_dict()})
            print(json.dumps({'strategy': name, 'nav': mark['nav'], 'cash': mark['cash']}, ensure_ascii=False))
        update_macro_regime_history(args.td_config, root / 'macro_regime_history.jsonl', end_date=args.trade_date)
        _record_market_evolution_safe(args.td_config, root / 'market_evolution_history.jsonl', args.trade_date, intraday_only=False)
        _write_daily_summary(root, args.trade_date)
        if args.email_to:
            return _send_from_logs(root, args, intraday=False)
        return
    all_specs = all_strategy_specs()
    if args.strategies == 'all':
        specs = all_specs
    elif args.strategies == 'default':
        specs = default_strategy_specs()
    elif args.strategies in ('macro', 'auction', 'intraday'):
        specs = tuple(s for s in all_specs if s.category == args.strategies)
    else:
        names = args.strategies.split(',')
        known = {s.name: s for s in all_specs}
        unknown = [name for name in names if name not in known]
        if unknown:
            parser.error('unknown strategies: ' + ', '.join(unknown))
        specs = tuple(known[name] for name in names)
    snapshots = load_backtest_snapshots(args.dataset, args.td_config, args.kaipan_cache, args.stock_static, cache_dir=args.cache_dir)
    print('RETROSPECTIVE_BACKFILL: latest plate membership, static names and historical Kaipan cohorts; historical visibility is unverified.')
    print(f'Signal dates: {snapshots[10].trade_date} .. {snapshots[-2].trade_date}; settlement: {snapshots[-1].trade_date}')
    print('| Strategy | Cost bps | Net Return % | EOD MDD % | Return/MDD | Buys/Signals | Avg Invested % | Sell Lockups | Ex-Best-Batch Return % |')
    print('|---|---:|---:|---:|---:|---:|---:|---:|---:|')
    for cost in (float(x) for x in args.cost_bps.split(',')):
        for spec in specs:
            r = _simulate(snapshots, spec, cost)
            without = _simulate(snapshots, spec, cost, r['best'])['return'] if r['best'] else r['return']
            ratio = f"{r['return']/r['mdd']:.2f}" if r['mdd'] else 'NA'
            print(f"| {spec.name} | {cost:g} | {r['return']:+.2f} | {r['mdd']:.2f} | {ratio} | {r['buys']}/{r['signals']} | {r['invested']:.2f} | {r['locks']} | {without:+.2f} |", flush=True)
