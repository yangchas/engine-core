#!/usr/bin/env python3
"""Run red-team tests and optional read-only production validation."""
import argparse
import json
import os
import re
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def duration_seconds(value):
    match = re.fullmatch(r'(\d+(?:\.\d+)?)(ms|s|m|h)', value)
    if not match:
        raise ValueError(f'unsupported duration: {value}')
    return float(match.group(1)) * {'ms': .001, 's': 1, 'm': 60, 'h': 3600}[match.group(2)]


def check_live():
    from engine_core.strategy_engine.engine import (all_strategy_specs, is_strategy_email_enabled,
        load_strategies_config, resolve_strategy_specs, resolve_unified_config, resolve_router_configs, strategy_run_mode)
    from engine_core.strategy_engine.unified_portfolio import UNIFIED_PORTFOLIO_NAME, ROUTER_PORTFOLIO_NAMES
    root = Path('/home/exedev/core-data')
    path = root / 'guardian-native/config.json'
    result = subprocess.run([str(root / 'guardian-native/guardiand'), 'validate', str(path)],
                            capture_output=True, text=True, check=False)
    if result.returncode or 'VALID' not in result.stdout:
        raise ValueError('guardiand validate failed or omitted VALID')
    raw = path.read_text(encoding='utf-8')
    if 'engine_core-live' in raw or 'trade_date=2026-10-29' in raw:
        raise ValueError('retired repository or hard-coded trade date in guardian configuration')
    cfg = json.loads(raw)
    hot, = [e for e in cfg['events'] if e.get('id') == 'kaipan_hot_092520']
    if min(duration_seconds(hot['timeout']), duration_seconds(hot['ladder'][0]['timeout'])) < 20:
        raise ValueError('kaipan hot timeout below 20 seconds')
    limit, = [e for e in cfg['events'] if e.get('id') == 'limit_up_detail_d1']
    if max(limit['args']['backfill_depth'], limit['ladder'][0]['args']['backfill_depth']) > 5:
        raise ValueError('limit up detail backfill exceeds 5')
    registry = json.loads((ROOT / 'src/engine_core/guardian/datasets.registry.json').read_text(encoding='utf-8'))
    plate, = [e for e in registry['items'] if e.get('id') == 'plate_members']
    if plate['fetch_job']['timeout_seconds'] < 900:
        raise ValueError('plate members timeout below 900 seconds')
    handlers = cfg['handlers']
    if not handlers:
        raise ValueError('no guardian handlers')
    for name, handler in handlers.items():
        if not Path(handler['cwd']).is_dir():
            raise ValueError(f'handler {name}: cwd missing')
        for key in ('argv', 'gate_argv'):
            if key not in handler:
                continue
            argv = handler[key]
            if not argv or not Path(argv[0]).exists():
                raise ValueError(f'handler {name}: {key} executable missing')
            for arg in argv[1:]:
                if arg.startswith('/') and not Path(arg).exists():
                    raise ValueError(f'handler {name}: {key} absolute path missing')
    event, = [e for e in cfg['events'] if e.get('id') == 'static_data_refresh_0850']
    if (event['args']['static_data_refresh']['dataset_refresh_days']['stock_static'] != 1
            or event['ladder'][0]['args']['static_data_refresh']['dataset_refresh_days']['stock_static'] != 1):
        raise ValueError('stock_static refresh period is not 1')
    premarket, = [e for e in cfg['events'] if e.get('id') == 'premarket_slice_0850']
    if event['trigger']['start'] == premarket['trigger']['start']:
        raise ValueError('static refresh collides with premarket slice')
    shadow, = [e for e in cfg['events'] if e.get('id') == 'shadow_strategy_0946']
    if shadow['trigger']['start'] < '09:48:00' or shadow['retry']['max_attempts'] < 6:
        raise ValueError('shadow strategy starts too early or has insufficient retries')
    config = root / 'shadow_strategies/strategies.json'
    if not config.is_file():
        raise ValueError('production strategies.json missing')
    strategies = load_strategies_config(config)
    enabled = resolve_strategy_specs(config)
    resolve_unified_config(strategies, {s.name for s in enabled})
    resolve_router_configs(strategies, {s.name for s in enabled})
    names = [s.name for s in all_strategy_specs()] + [UNIFIED_PORTFOLIO_NAME, *ROUTER_PORTFOLIO_NAMES]
    for mode in ('on', 'drain'):
        print(f'live {mode}: ' + ', '.join(n for n in names if strategy_run_mode(n, strategies) == mode), flush=True)
    print('live email: ' + ', '.join(n for n in names if is_strategy_email_enabled(n, strategies, allow_drain=True)), flush=True)
    print(f'live guardian: VALID, {len(handlers)} handlers, stock_static=1', flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check-live', action='store_true')
    args = parser.parse_args()
    env = os.environ.copy()
    # Do not let caller-supplied selection options silently bypass a gate.
    env.pop('PYTEST_ADDOPTS', None)
    env.pop('PYTEST_PLUGINS', None)
    env['PYTHONPATH'] = os.pathsep.join([str(ROOT / 'src'), str(ROOT / 'examples'), env.get('PYTHONPATH', '')])
    tests = ['tests/test_cyb_space_1b.py', 'tests/test_lkl_dragon.py', 'tests/test_tld_auction_lift.py', 'tests/test_egc45_strategy.py', 'tests/test_redteam_gate.py', 'tests/test_unified_portfolio.py',
             'tests/test_strategy_engine.py', 'tests/test_static_data.py', 'tests/test_market_evolution.py', 'tests/test_router_toolbox.py']
    result = subprocess.run([sys.executable, '-m', 'pytest', '-q', *tests], cwd=ROOT, env=env, check=False)
    passed = result.returncode == 0
    for i, title in enumerate(('overnight and drain', 'close recap fan-out', 'switch matrix',
                               'clean configuration', 'guardian and static refresh'), 1):
        print(f'Gate {i} ({title}): {"PASS" if passed else "FAIL (suite failed)"}', flush=True)
    if args.check_live and passed:
        try:
            sys.path.insert(0, str(ROOT / 'src'))
            check_live()
        except Exception as exc:
            print(f'Live checks: FAIL: {type(exc).__name__}: {exc}', flush=True)
            passed = False
    print(f'REDTEAM_GATE: {"PASS" if passed else "FAIL"}', flush=True)
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(main())
