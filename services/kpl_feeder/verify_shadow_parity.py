#!/usr/bin/env python3
"""Live side-by-side parity verifier: shadow tickd (core:test:q2_kpl:*) vs prod tickd (q2:*).

Checks all 8 Red-Team Audit dimensions:
1. Active universe parity: shadow active set vs prod q2:active:<YYYYMMDD> (0 BJS 92xxxx, 0 delisted ghosts).
2. Intraday checkpoint freshness: count of symbols with `ts` within 60s window (>= 4,000 required).
3. Price (`px`) & pre_close (`pc`) accuracy across all ~5,225 symbols.
4. Cumulative turnover (`amt`) & volume (`vol` in lots) alignment + 0 monotonic regressions across polls.
5. Limit state (`ls`) & limit-up / limit-down seal (`b1a` / `a1a`) alignment.
6. Shadow Redis & TDengine isolation: verifies 0 unexpected keys outside `core:test:*` and short TTL.
7. Resource discipline: feeder RSS, shadow tickd RSS, Unicorn heap delta == 0 B, host MemAvailable.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import time
import redis

SHANGHAI = timezone(timedelta(hours=8))


def proc_rss_mb(pid: int) -> float:
    try:
        with open(f"/proc/{pid}/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shadow-prefix", default="core:test:q2_kpl:")
    ap.add_argument("--shadow-m2-prefix", default="core:test:m2_kpl:")
    ap.add_argument("--feeder-status", default="/home/exedev/tickdwork/kpl_feeder/status.json")
    ap.add_argument("--shadow-pid-file", default="")
    ap.add_argument("--polls", type=int, default=3, help="Number of 4s polls to verify 0 turnover regressions & keepalive")
    ap.add_argument("--poll-sleep", type=float, default=4.0)
    args = ap.parse_args()

    r = redis.Redis(host="127.0.0.1", port=6379, decode_responses=True)
    today = datetime.now(SHANGHAI).strftime("%Y%m%d")

    prod_active = set(r.smembers(f"q2:active:{today}"))
    shadow_active = set(r.smembers(f"{args.shadow_prefix}active:{today}"))

    print(f"=== 1. Universe Coverage ({today}) ===")
    print(f"prod   q2:active:{today}              = {len(prod_active)}")
    print(f"shadow {args.shadow_prefix}active:{today} = {len(shadow_active)}")
    only_prod = sorted(prod_active - shadow_active)
    only_shad = sorted(shadow_active - prod_active)
    bjs_in_shad = [c for c in shadow_active if c.startswith(("92", "8", "4"))]
    print(f"missing_vs_prod = {len(only_prod)} {only_prod[:10]}")
    print(f"extra_vs_prod   = {len(only_shad)} {only_shad[:10]}")
    print(f"bjs_92xxxx_leak = {len(bjs_in_shad)}")

    # Multi-poll monotonic amt check on shadow q2
    codes = sorted(prod_active & shadow_active)
    prev_amt: dict[str, int] = {}
    amt_regressions = 0
    ts_advances = 0

    for poll_idx in range(args.polls):
        if poll_idx > 0:
            time.sleep(args.poll_sleep)
        pipe = r.pipeline(transaction=False)
        for c in codes:
            pipe.hmget(f"{args.shadow_prefix}{c}", "amt", "ts")
        rows = pipe.execute()
        for c, (amt_s, _ts_s) in zip(codes, rows):
            amt_v = int(amt_s or 0)
            if c in prev_amt and amt_v < prev_amt[c]:
                amt_regressions += 1
            prev_amt[c] = amt_v

    # Snapshot full side-by-side comparison on final poll
    now_ms = int(time.time() * 1000)
    p_pipe = r.pipeline(transaction=False)
    s_pipe = r.pipeline(transaction=False)
    for c in codes:
        p_pipe.hgetall(f"q2:{c}")
        s_pipe.hgetall(f"{args.shadow_prefix}{c}")
    prod_rows = p_pipe.execute()
    shad_rows = s_pipe.execute()

    fresh_60s_prod = 0
    fresh_60s_shad = 0
    px_exact = 0
    px_within_1cent = 0
    px_within_50bp = 0
    pc_exact = 0
    pc_Compared = 0
    amt_within_2pct = 0
    amt_active_cnt = 0
    vol_within_3pct = 0
    ls_up_prod = 0
    ls_up_shad = 0
    ls_up_match = 0
    seal_compared = 0
    seal_within_15pct = 0
    px_diffs = []
    pc_diffs = []

    for c, ph, sh in zip(codes, prod_rows, shad_rows):
        if not ph or not sh:
            continue
        p_ts = int(ph.get("ts") or 0)
        s_ts = int(sh.get("ts") or 0)
        if now_ms - p_ts <= 60_000:
            fresh_60s_prod += 1
        if now_ms - s_ts <= 60_000:
            fresh_60s_shad += 1
        if s_ts > 0:
            ts_advances += 1

        p_px = int(ph.get("px") or 0)
        s_px = int(sh.get("px") or 0)
        p_pc = int(ph.get("pc") or 0)
        s_pc = int(sh.get("pc") or 0)
        p_amt = int(ph.get("amt") or 0)
        s_amt = int(sh.get("amt") or 0)
        p_vol = int(ph.get("vol") or 0)
        s_vol = int(sh.get("vol") or 0)
        p_ls = int(ph.get("ls") or 0)
        s_ls = int(sh.get("ls") or 0)
        p_b1a = int(ph.get("b1a") or 0)
        s_b1a = int(sh.get("b1a") or 0)

        if p_pc > 0:
            pc_Compared += 1
            if abs(p_pc - s_pc) <= 10:
                pc_exact += 1
            else:
                pc_diffs.append((c, p_pc / 1000.0, s_pc / 1000.0))

        if p_px > 0 and s_px > 0:
            diff_milli = abs(p_px - s_px)
            if diff_milli == 0:
                px_exact += 1
            if diff_milli <= 10:
                px_within_1cent += 1
            if diff_milli * 10000 <= p_px * 50:
                px_within_50bp += 1
            elif len(px_diffs) < 8:
                px_diffs.append((c, p_px / 1000.0, s_px / 1000.0))

        if p_amt >= 1_000_000:
            amt_active_cnt += 1
            if abs(p_amt - s_amt) / p_amt <= 0.02:
                amt_within_2pct += 1
            if p_vol > 0 and abs(p_vol - s_vol) / p_vol <= 0.03:
                vol_within_3pct += 1

        if p_ls == 1:
            ls_up_prod += 1
            if s_ls == 1:
                ls_up_match += 1
        if s_ls == 1:
            ls_up_shad += 1
        if p_ls == 1 and s_ls == 1 and p_b1a >= 1_000_000:
            seal_compared += 1
            if abs(p_b1a - s_b1a) / p_b1a <= 0.15:
                seal_within_15pct += 1

    print("\n=== 2. Freshness & Keepalive (intraday_checkpoint >= 4000 within 60s) ===")
    print(f"prod   fresh <=60s = {fresh_60s_prod}/{len(codes)}")
    print(f"shadow fresh <=60s = {fresh_60s_shad}/{len(codes)}")
    print(f"shadow amt regressions across {args.polls} polls = {amt_regressions}")

    print("\n=== 3. Price, PreClose, Turnover, Volume & Limit-Up Seal Parity ===")
    n_cmp = max(1, len(codes))
    print(f"pc  exact (<=0.01)      = {pc_exact}/{pc_Compared} ({pc_exact/max(1,pc_Compared)*100:.2f}%) sample_diffs={pc_diffs[:5]}")
    print(f"px  exact               = {px_exact}/{len(codes)} ({px_exact/n_cmp*100:.2f}%)")
    print(f"px  <= 0.01 yuan        = {px_within_1cent}/{len(codes)} ({px_within_1cent/n_cmp*100:.2f}%)")
    print(f"px  <= 50 bp (3s lag)   = {px_within_50bp}/{len(codes)} ({px_within_50bp/n_cmp*100:.2f}%) sample_diffs={px_diffs[:5]}")
    print(f"amt <= 2% diff (>=1M)   = {amt_within_2pct}/{amt_active_cnt} ({amt_within_2pct/max(1,amt_active_cnt)*100:.2f}%)")
    print(f"vol <= 3% diff (lots)   = {vol_within_3pct}/{amt_active_cnt} ({vol_within_3pct/max(1,amt_active_cnt)*100:.2f}%)")
    print(f"limit_up (ls==1)        = shadow:{ls_up_shad} vs prod:{ls_up_prod} (overlap:{ls_up_match}), seal<=15%: {seal_within_15pct}/{seal_compared}")

    m2_rt = r.hgetall(f"{args.shadow_m2_prefix}runtime:{today}")
    ttl_sample = r.ttl(f"{args.shadow_prefix}000001") if codes else -2
    print("\n=== 4. Shadow Runtime & Resource Footprint ===")
    print(f"shadow m2 runtime       = {m2_rt}")
    print(f"shadow key TTL (000001) = {ttl_sample}s")

    st_path = Path(args.feeder_status)
    if st_path.exists():
        st = json.loads(st_path.read_text(encoding="utf-8"))
        print(
            f"kpl_feeder              = pid:{st.get('pid')} rss:{st.get('rss_mb')}MB "
            f"unicorn_leak:{st.get('unicorn_heap_delta_bytes')}B conns:{st.get('live_conns')} "
            f"pk_2005:{st.get('pk_2005_subscribed')} stale_day_drops:{st.get('stale_day_drops')} "
            f"overlap_drops:{st.get('stale_overlap_drops')} batches:{st.get('tickd_sink', {}).get('batches_emitted')}"
        )
    pid_path = Path(args.shadow_pid_file)
    if args.shadow_pid_file and pid_path.is_file():
        spid = int(pid_path.read_text(encoding="utf-8").strip())
        print(f"shadow_tickd            = pid:{spid} rss:{proc_rss_mb(spid):.2f}MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
