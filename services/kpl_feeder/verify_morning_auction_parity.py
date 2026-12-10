#!/usr/bin/env python3
"""Morning auction (09:15-09:25), 09:32 opening cutoff, and full-day mx/mn parity verifier.

Compares isolated shadow tickd Redis namespaces (`core:test:*_kpl:*`) against
live production tickd Redis keys (`q2:*`, `a2:*`, `core:auction:full:*`,
`market:opening:cutoff:*`) without writing to any production key or TDengine.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import redis

SHANGHAI = timezone(timedelta(hours=8))


def parse_json_safe(raw: str | None) -> dict | list:
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        return {}


def compare_a2(r: redis.Redis, yyyymmdd: str) -> None:
    print(f"\n=== A. Auction Top-200 Snapshots (a2:{yyyymmdd}:0920/0924/0925) ===")
    for tag in ("0920", "0924", "0925"):
        pk = f"a2:{yyyymmdd}:{tag}"
        sk = f"core:test:a2_kpl:{yyyymmdd}:{tag}"
        ph = r.hgetall(pk)
        sh = r.hgetall(sk)
        if not ph and not sh:
            print(f"  [{tag}] not yet emitted")
            continue
        p_meta = parse_json_safe(ph.get("meta"))
        s_meta = parse_json_safe(sh.get("meta"))
        p_amt = parse_json_safe(ph.get("top_amt"))
        s_amt = parse_json_safe(sh.get("top_amt"))
        p_br = parse_json_safe(ph.get("top_br"))
        s_br = parse_json_safe(sh.get("top_br"))

        p_amt_syms = {row.get("s") or row.get("symbol") for row in p_amt[:50] if isinstance(row, dict) and (row.get("s") or row.get("symbol"))} if isinstance(p_amt, list) else set()
        s_amt_syms = {row.get("s") or row.get("symbol") for row in s_amt[:50] if isinstance(row, dict) and (row.get("s") or row.get("symbol"))} if isinstance(s_amt, list) else set()
        p_br_syms = {row.get("s") or row.get("symbol") for row in p_br[:30] if isinstance(row, dict) and (row.get("s") or row.get("symbol"))} if isinstance(p_br, list) else set()
        s_br_syms = {row.get("s") or row.get("symbol") for row in s_br[:30] if isinstance(row, dict) and (row.get("s") or row.get("symbol"))} if isinstance(s_br, list) else set()

        print(
            f"  [{tag}] meta_n prod={p_meta.get('n') if isinstance(p_meta, dict) else None} "
            f"shadow={s_meta.get('n') if isinstance(s_meta, dict) else None} | "
            f"top50_amt_overlap={len(p_amt_syms & s_amt_syms)}/{len(p_amt_syms)} | "
            f"top30_seal_overlap={len(p_br_syms & s_br_syms)}/{len(p_br_syms)}"
        )


def compare_auction_full(r: redis.Redis, iso_date: str) -> None:
    print(f"\n=== B. Full Auction Views (core:auction:full:{iso_date}:0920/0924/0925) ===")
    for tag in ("0920", "0924", "0925"):
        pk = f"core:auction:full:{iso_date}:{tag}"
        sk = f"core:test:auction_full:{iso_date}:{tag}"
        p_raw = r.get(pk)
        s_raw = r.get(sk)
        if not p_raw and not s_raw:
            print(f"  [{tag}] not yet emitted")
            continue
        p_map = parse_json_safe(p_raw)
        s_map = parse_json_safe(s_raw)
        if not isinstance(p_map, dict) or not isinstance(s_map, dict):
            print(f"  [{tag}] malformed payload prod_ok={bool(p_raw)} shad_ok={bool(s_raw)}")
            continue
        common = set(p_map.keys()) & set(s_map.keys())
        px_ok = amt_ok = amt_n = br_ok = br_n = 0
        for sym in common:
            pr, sr = p_map[sym], s_map[sym]
            p_px, s_px = int(pr.get("price_milli") or 0), int(sr.get("price_milli") or 0)
            if p_px > 0 and abs(p_px - s_px) <= max(10, int(p_px * 0.005)):
                px_ok += 1
            p_am, s_am = int(pr.get("amount_yuan") or 0), int(sr.get("amount_yuan") or 0)
            if p_am >= 1_000_000:
                amt_n += 1
                if abs(p_am - s_am) / p_am <= 0.15:
                    amt_ok += 1
            p_br, s_br = int(pr.get("bid_amount_yuan") or 0), int(sr.get("bid_amount_yuan") or 0)
            if p_br >= 5_000_000:
                br_n += 1
                if abs(p_br - s_br) / p_br <= 0.20:
                    br_ok += 1
        print(
            f"  [{tag}] rows prod={len(p_map)} shadow={len(s_map)} common={len(common)} | "
            f"px<=50bp={px_ok}/{len(common)} ({px_ok/max(1,len(common))*100:.2f}%) | "
            f"amt<=15%={amt_ok}/{amt_n} ({amt_ok/max(1,amt_n)*100:.2f}%) | "
            f"seal(>=5M)<=20%={br_ok}/{br_n} ({br_ok/max(1,br_n)*100:.2f}%)"
        )


def compare_opening_cutoff(r: redis.Redis, yyyymmdd: str) -> None:
    print(f"\n=== C. 09:32:10 Opening Cutoff (market:opening:cutoff:{yyyymmdd}:0932) ===")
    pm = r.hgetall(f"market:opening:cutoff:{yyyymmdd}:0932:meta")
    sm = r.hgetall(f"core:test:opening:cutoff:{yyyymmdd}:0932:meta")
    if not pm and not sm:
        print("  not yet emitted")
        return
    print(f"  prod   meta: rows={pm.get('row_count')} integrity={pm.get('snapshot_integrity_status')} valid_ls={pm.get('limit_state_valid_count')}")
    print(f"  shadow meta: rows={sm.get('row_count')} integrity={sm.get('snapshot_integrity_status')} valid_ls={sm.get('limit_state_valid_count')}")
    p_doc = parse_json_safe(r.get(f"market:opening:cutoff:{yyyymmdd}:0932:payload"))
    s_doc = parse_json_safe(r.get(f"core:test:opening:cutoff:{yyyymmdd}:0932:payload"))
    p_rows = {row["symbol"]: row for row in (p_doc.get("rows") or [])} if isinstance(p_doc, dict) else {}
    s_rows = {row["symbol"]: row for row in (s_doc.get("rows") or [])} if isinstance(s_doc, dict) else {}
    common = set(p_rows) & set(s_rows)
    px_ok = amt_ok = amt_n = ls_ok = 0
    for sym in common:
        pr, sr = p_rows[sym], s_rows[sym]
        p_px, s_px = int(pr.get("px_milli") or 0), int(sr.get("px_milli") or 0)
        if p_px > 0 and abs(p_px - s_px) <= max(10, int(p_px * 0.005)):
            px_ok += 1
        p_am, s_am = int(pr.get("amount_2m_yuan") or 0), int(sr.get("amount_2m_yuan") or 0)
        if p_am >= 1_000_000:
            amt_n += 1
            if abs(p_am - s_am) / p_am <= 0.10:
                amt_ok += 1
        if pr.get("limit_state") == sr.get("limit_state"):
            ls_ok += 1
    print(
        f"  common={len(common)} | px<=50bp={px_ok}/{len(common)} ({px_ok/max(1,len(common))*100:.2f}%) | "
        f"amt<=10%={amt_ok}/{amt_n} ({amt_ok/max(1,amt_n)*100:.2f}%) | "
        f"limit_state_exact={ls_ok}/{len(common)} ({ls_ok/max(1,len(common))*100:.2f}%)"
    )


def compare_q2_extremes_and_feeder(r: redis.Redis, yyyymmdd: str, feeder_status_path: Path) -> None:
    print(f"\n=== D. Full-Day mx/mn & Feeder Pre-09:15 Gate / 09:50 WAL Cutoff ===")
    codes = sorted(set(r.smembers(f"q2:active:{yyyymmdd}")) & set(r.smembers(f"core:test:q2_kpl:active:{yyyymmdd}")))
    p_pipe = r.pipeline(transaction=False)
    s_pipe = r.pipeline(transaction=False)
    for c in codes:
        p_pipe.hmget(f"q2:{c}", "px", "pc", "mx", "mn", "amt", "ls", "b1a", "a1a")
        s_pipe.hmget(f"core:test:q2_kpl:{c}", "px", "pc", "mx", "mn", "amt", "ls", "b1a", "a1a")
    mx_ok = mn_ok = mx_n = ls_up_p = ls_up_s = ls_up_m = ls_dn_p = ls_dn_s = ls_dn_m = 0
    for p, s in zip(p_pipe.execute(), s_pipe.execute()):
        pmx, smx = int(p[2] or 0), int(s[2] or 0)
        pmn, smn = int(p[3] or 0), int(s[3] or 0)
        if pmx > 0 and smx > 0:
            mx_n += 1
            if abs(pmx - smx) <= max(10, int(pmx * 0.005)):
                mx_ok += 1
            if abs(pmn - smn) <= max(10, int(pmn * 0.005)):
                mn_ok += 1
        pls, sls = int(p[5] or 0), int(s[5] or 0)
        if pls == 1:
            ls_up_p += 1
            if sls == 1:
                ls_up_m += 1
        if sls == 1:
            ls_up_s += 1
        if pls == -1:
            ls_dn_p += 1
            if sls == -1:
                ls_dn_m += 1
        if sls == -1:
            ls_dn_s += 1
    print(f"  common_active={len(codes)} | mx<=50bp={mx_ok}/{mx_n} ({mx_ok/max(1,mx_n)*100:.2f}%) | mn<=50bp={mn_ok}/{mx_n} ({mn_ok/max(1,mx_n)*100:.2f}%)")
    print(f"  limit_up: shadow={ls_up_s} vs prod={ls_up_p} (overlap={ls_up_m}) | limit_down: shadow={ls_dn_s} vs prod={ls_dn_p} (overlap={ls_dn_m})")

    if feeder_status_path.exists():
        st = json.loads(feeder_status_path.read_text(encoding="utf-8"))
        print(
            f"  feeder: rss={st.get('rss_mb')}MB unicorn_leak={st.get('unicorn_heap_delta_bytes')}B "
            f"conns={st.get('live_conns')} stale_day_drops={st.get('stale_day_drops')} "
            f"overlap_drops={st.get('stale_overlap_drops')} wal_rows={st.get('wal_delta_rows')} "
            f"wal_mb={st.get('wal_mb')}MB batches={st.get('tickd_sink', {}).get('batches_emitted')}"
        )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="", help="Trade date YYYY-MM-DD (default today Shanghai)")
    ap.add_argument("--feeder-status", default="/home/exedev/tickdwork/kpl_feeder/status.json")
    args = ap.parse_args()

    now_dt = datetime.now(SHANGHAI)
    iso_date = args.date or now_dt.strftime("%Y-%m-%d")
    yyyymmdd = iso_date.replace("-", "")
    r = redis.Redis(host="127.0.0.1", port=6379, decode_responses=True)

    print(f"Morning Shadow Parity Report | trade_date={iso_date} | now={now_dt.isoformat(timespec='seconds')}")
    compare_a2(r, yyyymmdd)
    compare_auction_full(r, iso_date)
    compare_opening_cutoff(r, yyyymmdd)
    compare_q2_extremes_and_feeder(r, yyyymmdd, Path(args.feeder_status))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
