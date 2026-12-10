#!/usr/bin/env bash
set -euo pipefail

# Decoupled dual-source switcher for tickd.service:
#   tickd-switch.sh {kpl|rabbitmq|status} [--force-midday] [--seed-checkpoint <path>]
#
# Canonical Contract enforced across BOTH sources:
#   - DataRecord.a (amt_yuan)  : cumulative daily turnover in yuan (monotonic >= 09:25)
#   - DataRecord.v (vol_units) : cumulative daily volume in LOTS (100 shares), NEVER instant delta
#   - q2 iv / ia / ln          : ALWAYS derived inside tickd by TickDeltaCalculator (upstream sends 0)
#   - Missing orderbook levels : explicitly 0 (NEVER fabricated); declared in core:meta:tickd_source:<YYYYMMDD>

export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
export TZ="Asia/Shanghai"

WORK_DIR="/home/exedev/tickdwork"
ENV_LINK="${WORK_DIR}/source.env"
ENV_KPL="${WORK_DIR}/source.kpl.env"
ENV_RMQ="${WORK_DIR}/source.rabbitmq.env"
SOCK_PATH="${WORK_DIR}/tickd_feed.sock"
AUDIT_LOG="${WORK_DIR}/source_switch_audit.jsonl"
ENG_PY="/home/exedev/services/engine-next/shared/venv/bin/python"

cmd="${1:-status}"
force_midday=0
seed_checkpoint=""
shift "$(( $# > 0 ? 1 : 0 ))"
while (($#)); do
    case "$1" in
        --force-midday) force_midday=1; shift ;;
        --seed-checkpoint) [[ $# -ge 2 && -n "$2" ]] || { echo "missing checkpoint path" >&2; exit 2; }; seed_checkpoint="$2"; shift 2 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done

current_source() {
    if [[ -L "$ENV_LINK" ]]; then
        local target
        target="$(readlink -f "$ENV_LINK")"
        case "$target" in
            *source.kpl.env) echo "kpl" ;;
            *source.rabbitmq.env) echo "rabbitmq" ;;
            *) echo "unknown($target)" ;;
        esac
    else
        echo "uninitialized"
    fi
}

check_window_guard() {
    local hms
    hms="$(date +%H%M%S)"
    # Protect 09:15:00 - 09:46:30 auction & TDengine stock_tick_v2 write window against mid-window schema mix
    if (( 10#$hms >= 91500 && 10#$hms <= 94630 && force_midday == 0 )); then
        echo "[BLOCKED] Current time is ${hms} (inside 09:15-09:46:30 auction/TD write window)." >&2
        echo "Switching mid-window mixes full-5level and focus-72 schemas inside the same day's stock_tick_v2." >&2
        echo "Re-run with --force-midday only for emergency failover." >&2
        exit 1
    fi
}

write_source_metadata() {
    local mode="$1"
    local midday_flag="$2"
    "$ENG_PY" - "$mode" "$midday_flag" "$AUDIT_LOG" <<'PY'
import json, os, sys, redis
from datetime import datetime, timedelta, timezone
from pathlib import Path

mode, midday_flag, audit_log = sys.argv[1], sys.argv[2] == "1", Path(sys.argv[3])
SH = timezone(timedelta(hours=8))
now = datetime.now(SH)
today = now.strftime("%Y%m%d")

if mode == "kpl":
    meta = {
        "trade_date": today,
        "active_source": "kpl_unix",
        "switched_at": now.isoformat(timespec="seconds"),
        "midday_switched": midday_flag,
        "capabilities": {
            "vol_mode": "cumulative_lots",
            "vol_provenance": "focus_2005_raw_else_vwap_accum",
            "amt_mode": "cumulative_yuan",
            "flow_mode": "tickd_derived_delta",
            "orderbook_coverage": "focus_72_plus_zt_b1a_else_zero",
            "auction_rest_coverage": "focus_72_only_else_zero",
            "st_and_ipo_flags": "stock_static_exact",
        },
    }
else:
    meta = {
        "trade_date": today,
        "active_source": "rabbitmq",
        "switched_at": now.isoformat(timespec="seconds"),
        "midday_switched": midday_flag,
        "capabilities": {
            "vol_mode": "cumulative_lots",
            "vol_provenance": "exchange_raw",
            "amt_mode": "cumulative_yuan",
            "flow_mode": "tickd_derived_delta",
            "orderbook_coverage": "full_5level",
            "auction_rest_coverage": "full_5level",
            "st_and_ipo_flags": "code_prefix_inferred",
        },
    }

payload = json.dumps(meta, ensure_ascii=False, separators=(",", ":"))
r = redis.Redis(host="127.0.0.1", port=6379, decode_responses=True)
r.set(f"core:meta:tickd_source:{today}", payload, ex=7 * 86400)
r.set("core:meta:tickd_source:latest", payload, ex=7 * 86400)
with audit_log.open("a", encoding="utf-8") as f:
    f.write(payload + "\n")
registry = Path(os.environ.get("CORE_DATA_ROOT") or Path.home() / "core-data") / "tickd_source_registry.jsonl"
registry.parent.mkdir(parents=True, exist_ok=True)
with registry.open("a", encoding="utf-8") as f:
    f.write(payload + "\n")
    f.flush()
    os.fsync(f.fileno())
print(f"[META] core:meta:tickd_source:{today} -> {meta['active_source']} ({meta['capabilities']['orderbook_coverage']})")
PY
}

verify_contract() {
    local mode="$1"
    "$ENG_PY" - "$mode" <<'PY'
import json, statistics, sys, time, redis
from datetime import datetime, timedelta, timezone
from pathlib import Path

mode = sys.argv[1]
SH = timezone(timedelta(hours=8))
now = datetime.now(SH)
today = now.strftime("%Y%m%d")
hms = now.hour * 10000 + now.minute * 100 + now.second
in_trading = (91500 <= hms <= 113000) or (130000 <= hms <= 150000)

r = redis.Redis(host="127.0.0.1", port=6379, decode_responses=True)
active = set(r.smembers(f"q2:active:{today}"))
bjs = [c for c in active if c.startswith(("92", "8", "4"))]
rt = r.hgetall(f"m2:runtime:{today}")
meta = r.get(f"core:meta:tickd_source:{today}")

now_ms = int(time.time() * 1000)
rt_ts = int(rt.get("ts") or 0)
lag_s = round((now_ms - rt_ts) / 1000.0, 2) if rt_ts else -1

# Sample 300 active stocks to verify canonical units:
# 1) amt / (vol * px) must be ~100 (proving vol is cumulative LOTS = 100 shares, NOT shares or instant delta!)
# 2) freshness <= 60s during trading hours
codes = sorted(active)
pipe = r.pipeline(transaction=False)
for c in codes:
    pipe.hmget(f"q2:{c}", "px", "amt", "vol", "iv", "ia", "ln", "ts")
rows = pipe.execute()

fresh_60s = 0
ratios = []
nonzero_iv = 0
for px_s, amt_s, vol_s, iv_s, ia_s, ln_s, ts_s in rows:
    ts_v = int(ts_s or 0)
    if ts_v > 0 and now_ms - ts_v <= 60_000:
        fresh_60s += 1
    if int(iv_s or 0) > 0:
        nonzero_iv += 1
    px = int(px_s or 0) / 1000.0
    amt = int(amt_s or 0)
    vol = int(vol_s or 0)
    if amt >= 10_000_000 and vol > 0 and px > 0:
        ratios.append(amt / (vol * px))

med_ratio = round(statistics.median(ratios), 2) if ratios else 0.0
print(f"=== Post-Switch Contract Audit ({mode}, {now.strftime('%H:%M:%S')}) ===")
print(f"  q2:active:{today}        = {len(active)} (bjs_92xxxx={len(bjs)})")
print(f"  m2:runtime lag_s         = {lag_s}s (source_in={rt.get('source_in')}, source_rej={rt.get('source_rej')})")
print(f"  q2 fresh <=60s           = {fresh_60s}/{len(active)} (nonzero_iv_now={nonzero_iv})")
print(f"  vol unit check amt/(v*p) = median {med_ratio} (expected ~100.0 lots, samples={len(ratios)})")
print(f"  source metadata          = {meta}")
if mode == "kpl":
    stp = Path("/home/exedev/tickdwork/kpl_feeder/status.json")
    if stp.exists():
        st = json.loads(stp.read_text())
        print(f"  kpl-feeder               = status:{st.get('status')} conns:{st.get('live_conns')} rss:{st.get('rss_mb')}MB unicorn_leak:{st.get('unicorn_heap_delta_bytes')}B batches:{st.get('tickd_sink',{}).get('batches_emitted')}")

assert len(bjs) == 0, f"BJS leak detected: {bjs[:5]}"
if in_trading:
    assert len(active) >= 5000, f"active count too low: {len(active)}"
    assert fresh_60s >= 4500, f"fresh_60s too low: {fresh_60s}"
    if ratios:
        assert 85.0 <= med_ratio <= 115.0, f"vol unit mismatch! median amt/(vol*px)={med_ratio}"
print("CONTRACT_AUDIT_PASS")
PY
}

show_status() {
    echo "active_profile : $(current_source)"
    echo "tickd_binary   : $(readlink -f /home/exedev/services/tickd/current)"
    echo -n "tickd.service  : "; systemctl is-active tickd.service || true
    echo -n "kpl-feeder     : "; systemctl is-active kpl-feeder.service || true
    echo -n "reload.timer   : "; systemctl is-active kpl-feeder-reload.timer || true
    verify_contract "$(current_source)" || true
}

switch_to_kpl() {
    check_window_guard
    [[ -f "$ENV_KPL" ]] || { echo "[ERR] missing $ENV_KPL" >&2; exit 1; }
    mkdir -p "${WORK_DIR}/kpl_feeder" "${WORK_DIR}/logs"

    # Seed today's morning intraday O/H/L/vol checkpoint if available (prevents midday vol jump)
    local today_tag shadow_ckpt prod_ckpt hms midday
    today_tag="$(date +%Y%m%d)"
    hms="$(date +%H%M%S)"
    midday=0
    if (( 10#$hms >= 92500 && 10#$hms <= 150500 )); then
        midday=1
    fi
    shadow_ckpt="$seed_checkpoint"
    prod_ckpt="${WORK_DIR}/kpl_feeder/intraday_state_${today_tag}.json.gz"
    if [[ -n "$shadow_ckpt" && -f "$shadow_ckpt" && ! -f "$prod_ckpt" ]]; then
        cp "$shadow_ckpt" "$prod_ckpt"
        echo "[SEED] copied today's morning intraday checkpoint (${today_tag}) -> ${prod_ckpt}"
    fi

    ln -sfn "$ENV_KPL" "$ENV_LINK"
    sudo systemctl restart tickd.service
    for _ in $(seq 1 40); do
        [[ -S "$SOCK_PATH" ]] && break
        sleep 0.1
    done
    [[ -S "$SOCK_PATH" ]] || { echo "[ERR] tickd did not bind $SOCK_PATH" >&2; exit 1; }

    sudo systemctl enable kpl-feeder.service kpl-feeder-reload.timer >/dev/null
    sudo systemctl restart kpl-feeder.service
    sudo systemctl start kpl-feeder-reload.timer
    write_source_metadata "kpl" "$midday"

    echo "[WAIT] waiting 16s for 24-conn kpl-feeder bootstrap & first full-market batches..."
    sleep 16
    systemctl is-active tickd.service kpl-feeder.service kpl-feeder-reload.timer
    verify_contract "kpl"
}

switch_to_rabbitmq() {
    check_window_guard
    [[ -f "$ENV_RMQ" ]] || { echo "[ERR] missing $ENV_RMQ" >&2; exit 1; }
    local hms midday
    hms="$(date +%H%M%S)"
    midday=0
    if (( 10#$hms >= 92500 && 10#$hms <= 150500 )); then
        midday=1
    fi

    sudo systemctl stop kpl-feeder-reload.timer kpl-feeder.service 2>/dev/null || true
    sudo systemctl disable kpl-feeder-reload.timer kpl-feeder.service 2>/dev/null || true
    ln -sfn "$ENV_RMQ" "$ENV_LINK"
    sudo systemctl restart tickd.service
    write_source_metadata "rabbitmq" "$midday"

    sleep 5
    systemctl is-active tickd.service
    verify_contract "rabbitmq" || true
}

case "$cmd" in
    kpl)      switch_to_kpl ;;
    rabbitmq) switch_to_rabbitmq ;;
    status)   show_status ;;
    *)
        echo "Usage: $0 {kpl|rabbitmq|status} [--force-midday] [--seed-checkpoint <path>]" >&2
        exit 2
        ;;
esac
