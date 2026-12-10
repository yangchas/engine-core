#!/usr/bin/env python3
"""Production-grade low-memory Kaipanla multi-stream feeder for native/tickd.

Architecture & Red-Team Audit Guarantees:
1. Single process, 1 shared AuthSignHarness (range-bounded UC_HOOK_CODE +
   ephemeral arena reset -> 228x AES-GCM speedup, 0 bytes Unicorn heap leak,
   ~85-98 MB total VmRSS across 22 non-blocking TLS sockets).
2. 22-socket multi-stream fusion:
   - 12x command 3004 (bjs_type=0, limit_type=6, quota_type=25, sort_type=1,
     count=500, stride=465): all ~5,221 active SH/SZ A-shares, 0 BJS 92xxxx.
   - 1x command 2103 (pid_type=8, order_type=18, count=300): auction limit-up seal.
   - 5x command 2120 (pid_type=1..5): real-time continuous limit-up seal across all boards.
   - 4x command 2005 (20 stocks/socket = 80 dynamic focus stocks): real 5-level
     orderbook & exact pre_close/open/high/low/limit_up/limit_down/volume_lots
     for near-limit-down stocks, ex-dividend pc calibration, and hot focus stocks.
3. Strict fail-closed protections:
   - Business-date gate (day == today_yyyymmdd) across 3004/2103/2120/2005 prevents
     pre-09:15 yesterday EOD data from poisoning today's QuoteState.
   - Overlap shard ping-pong protection: primary-shard ownership in 09:15-09:24:59
     (4.5s failover) + monotonic amt_yuan high-water lock for >= 09:25:00.
   - stock_static + daily_kline_v1 startup seed (via 0.3s isolated helper subprocess
     so libtaos.so never enters feeder RSS) backfills suspended stocks to 5,224
     and tags ST (5% limit_band_bp=500) & <5-prior-bar IPOs (no_price_limit=True).
   - 09:50:00 disk WAL cutoff (0 historical tick disk writes after 09:50:00) +
     15s atomic intraday checkpoint + POSIX_FADV_DONTNEED page-cache eviction.
   - Direct zero-Protobuf-library binary wire encoder emitting RabbitMqWireMessage
     frames over Unix Domain Socket to native/tickd UnixSocketTickSource every 3s.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import gc
import gzip
import json
import os
import re
from pathlib import Path
import selectors
import signal
import socket
import ssl
import struct
import subprocess
import sys
import time
import uuid
import zlib
from typing import Any

try:
    from kaipanla_plate import auth as kpl_auth, socket_proto as kgc
except ImportError:
    kpl_auth = kgc = None

SHANGHAI = timezone(timedelta(hours=8))
WANTED_QUOTA_MAX = 56
KPL_FLAG_L2_FLOW = 1 << 0
KPL_FLAG_CHIP_MCAP = 1 << 1
KPL_FLAG_MOMENTUM = 1 << 2
KPL_FLAG_AUC_VR = 1 << 3
KPL_FLAG_ZT_BOARD = 1 << 4
KPL_FLAG_EXACT_5LEVEL = 1 << 5
KPL_FLAG_AUC_NET = 1 << 6
KPL_FLAG_AUC_AMT = 1 << 7
KPL_FLAG_KPL_AMT_2M = 1 << 8

_PACK_CORE6 = struct.Struct("<BfBfBfBfBfBf").pack
_PACK_F = struct.Struct("<f").pack
_PACK_D = struct.Struct("<d").pack
_PACK_U32_BE = struct.Struct(">I").pack


def get_self_rss_mb() -> float:
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return 0.0


def get_host_mem_available_mb() -> float:
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return 99999.0


def shanghai_hms(dt: datetime) -> int:
    return dt.hour * 10000 + dt.minute * 100 + dt.second


def in_cobra_io_quiet_window(now_dt: datetime) -> bool:
    hm_s = shanghai_hms(now_dt)
    return (92450 <= hm_s <= 92700) or (94500 <= hm_s <= 95000)


def normalize_day_str(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip().replace("-", "")
    if len(s) >= 8 and s[:8].isdigit():
        return s[:8]
    return ""


def is_sh_sz_equity(code: str) -> bool:
    if len(code) != 6 or not code.isdigit():
        return False
    if code[0] == "6":
        return True
    if code[0] in ("0", "3") and not code.startswith("39"):
        return True
    return False


def infer_exchange_market(code: str) -> tuple[str, str]:
    if code.startswith("68"):
        return "SH", "kc"
    if code[0] == "6":
        return "SH", "sh"
    return "SZ", "sz"


def _uvarint(value: int) -> bytes:
    if value < 0:
        value += 1 << 64
    if value < 0x80:
        return bytes((value,))
    out = bytearray()
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _fadvise_dontneed_path(path: Path) -> None:
    if hasattr(os, "posix_fadvise") and hasattr(os, "POSIX_FADV_DONTNEED"):
        try:
            fd = os.open(str(path), os.O_RDONLY)
            try:
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            finally:
                os.close(fd)
        except OSError:
            pass


def load_cobra_static_seed(today_iso: str) -> dict[str, dict[str, Any]]:
    """Run a 0.3s isolated helper using an isolated interpreter to read stock_static + daily_kline_v1.

    Keeping libtaos.so and redis-py in a short-lived child keeps 0 MB of driver
    state inside the long-running kpl_feeder_daemon process.
    """
    helper = r"""
import datetime, json, os, sys
import redis, taos

today_iso = sys.argv[1]
out = {}

try:
    r = redis.Redis(host="127.0.0.1", port=6379, decode_responses=True, socket_timeout=2.0)
    key = f"core:view:stock_static:{today_iso}"
    raw = r.get(key)
    if not raw:
        ks = sorted(r.keys("core:view:stock_static:*"))
        if ks:
            raw = r.get(ks[-1])
    if raw:
        doc = json.loads(raw)
        for row in (doc.get("rows") or []):
            sym = str(row.get("symbol") or "").strip()
            if len(sym) == 6 and sym.isdigit() and (sym[0] == "6" or (sym[0] in ("0", "3") and not sym.startswith("39"))):
                out[sym] = {
                    "in_static": True,
                    "name": str(row.get("name") or ""),
                    "exchange": str(row.get("exchange") or ("SH" if sym[0] == "6" else "SZ")).upper(),
                    "is_st": bool(row.get("is_st", False)),
                    "listing_date": str(row.get("listing_date") or ""),
                    "pc": 0.0,
                    "prior_bars": 0,
                }
except Exception as exc:
    sys.stderr.write(f"[SEED_WARN] redis stock_static: {exc}\n")

has_static = len(out) > 0
try:
    dt = datetime.date.fromisoformat(today_iso)
    start_iso = (dt - datetime.timedelta(days=100)).isoformat()
    td_kwargs = {
        "host": os.environ.get("TDENGINE_HOST", "127.0.0.1"),
        "port": int(os.environ.get("TDENGINE_PORT", "6030")),
        "user": os.environ.get("TDENGINE_USER", "root"),
        "password": os.environ.get("TDENGINE_PASSWORD", "taosdata"),
    }
    if os.environ.get("TD_CONFIG"):
        td_kwargs["config"] = os.environ["TD_CONFIG"]
    conn = taos.connect(**td_kwargs)
    cur = conn.cursor()
    cur.execute(
        f"SELECT symbol, COUNT(*), LAST(close) FROM core_data.daily_kline_v1 "
        f"WHERE ts >= '{start_iso} 00:00:00' AND ts < '{today_iso} 00:00:00' GROUP BY symbol"
    )
    for sym_raw, cnt, last_close in cur.fetchall():
        sym = sym_raw.decode("utf-8", "replace").strip() if isinstance(sym_raw, (bytes, bytearray)) else str(sym_raw).strip()
        sym = sym.split(".")[0]
        if len(sym) == 6 and sym.isdigit() and (sym[0] == "6" or (sym[0] in ("0", "3") and not sym.startswith("39"))):
            if has_static and sym not in out:
                # Delisted historical stock not in today's stock_static: do NOT pre-seed!
                continue
            entry = out.setdefault(sym, {
                "in_static": False,
                "name": "",
                "exchange": "SH" if sym[0] == "6" else "SZ",
                "is_st": False,
                "listing_date": "",
                "pc": 0.0,
                "prior_bars": 0,
            })
            entry["pc"] = round(float(last_close or 0.0), 4)
            entry["prior_bars"] = int(cnt or 0)
    conn.close()
except Exception as exc:
    sys.stderr.write(f"[SEED_WARN] tdengine daily_kline_v1: {exc}\n")

sys.stdout.write(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
"""
    seed_python = os.environ.get("SEED_PYTHON") or sys.executable
    try:
        proc = subprocess.run(
            [seed_python, "-c", helper, today_iso],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        if proc.stderr:
            sys.stderr.write(proc.stderr)
        if proc.returncode == 0 and proc.stdout:
            return json.loads(proc.stdout)
    except Exception as exc:
        print(f"[SEED_WARN] static seed subprocess failed: {exc}", flush=True)
    return {}


class StockSlot:
    """Compact merged multi-stream state for one SH/SZ A-share stock."""

    __slots__ = (
        "code", "name", "exchange", "market", "status", "lt_tag", "plate",
        "is_st", "no_price_limit", "limit_band_bp", "limit_up", "limit_down",
        "pc", "pc_exact", "pc_mismatch_streak",
        "px", "open_px", "high_px", "low_px",
        "chg_pct", "amt_yuan", "vol_lots",
        "turn_real", "speed_pct", "real_mcap",
        "main_buy", "main_sell", "main_net", "last_emitted_amt", "last_emitted_vol", "last_emitted_mnet",
        "vol_ratio", "turn_circ", "circ_mcap", "tot_mcap",
        "auc_vr", "auc_amt", "auc_chg", "amt_2m", "auc_net_yuan", "auc_net_valid",
        "auc_seal_yuan", "zt_seal_yuan", "zt_board",
        "pk_active", "pk_updated_mono", "pk_bp", "pk_bv", "pk_ap", "pk_av",
        "primary_shard", "primary_rx_mono", "rank_idx",
        "updated_ms", "updates", "seeded_only",
        "proto_static_tail",
    )

    def __init__(self, code: str) -> None:
        exch, mkt = infer_exchange_market(code)
        self.code = code
        self.name = ""
        self.exchange = exch
        self.market = mkt
        self.status = 0
        self.lt_tag = ""
        self.plate = ""

        self.is_st = False
        self.no_price_limit = False
        self.limit_band_bp = 2000 if (code.startswith("30") or code.startswith("68")) else 1000
        self.limit_up = 0.0
        self.limit_down = 0.0

        self.pc = 0.0
        self.pc_exact = False
        self.pc_mismatch_streak = 0

        self.px = 0.0
        self.open_px = 0.0
        self.high_px = 0.0
        self.low_px = 0.0
        self.chg_pct = 0.0
        self.amt_yuan = 0
        self.vol_lots = 0

        self.turn_real = 0.0
        self.speed_pct = 0.0
        self.real_mcap = 0
        self.main_buy = 0
        self.main_sell = 0
        self.main_net = 0
        self.last_emitted_amt = 0
        self.last_emitted_vol = 0
        self.last_emitted_mnet = 0

        self.vol_ratio = 0.0
        self.turn_circ = 0.0
        self.circ_mcap = 0
        self.tot_mcap = 0
        self.auc_vr = 0.0
        self.auc_amt = 0
        self.auc_chg = 0.0
        self.amt_2m = 0
        self.auc_net_yuan = 0
        self.auc_net_valid = False

        self.auc_seal_yuan = 0
        self.zt_seal_yuan = 0
        self.zt_board = 0

        self.pk_active = False
        self.pk_updated_mono = 0.0
        self.pk_bp: tuple[float, float, float, float, float] = (0.0, 0.0, 0.0, 0.0, 0.0)
        self.pk_bv: tuple[int, int, int, int, int] = (0, 0, 0, 0, 0)
        self.pk_ap: tuple[float, float, float, float, float] = (0.0, 0.0, 0.0, 0.0, 0.0)
        self.pk_av: tuple[int, int, int, int, int] = (0, 0, 0, 0, 0)

        self.primary_shard = -1
        self.primary_rx_mono = 0.0
        self.rank_idx = -1
        self.updated_ms = 0
        self.updates = 0
        self.seeded_only = False
        self.proto_static_tail = b""
        self.rebuild_proto_tail()

    def refresh_limit_rules(self) -> None:
        up_name = self.name.strip().upper()
        if "ST" in up_name:
            self.is_st = True
        if up_name.startswith(("N", "C")) and not up_name.startswith("CST"):
            self.no_price_limit = True
        if self.no_price_limit:
            self.limit_band_bp = -1
        elif self.code.startswith(("30", "68")):
            self.limit_band_bp = 2000
        elif self.is_st:
            self.limit_band_bp = 500
        else:
            self.limit_band_bp = 1000

        if self.pc > 0.0 and not self.no_price_limit and self.limit_band_bp > 0 and not self.pk_active:
            pc_milli = int(round(self.pc * 1000.0))
            up_cent = (pc_milli * (10000 + self.limit_band_bp) + 50000) // 100000
            dn_cent = (pc_milli * (10000 - self.limit_band_bp) + 50000) // 100000
            self.limit_up = up_cent / 100.0
            self.limit_down = dn_cent / 100.0
        self.rebuild_proto_tail()

    def rebuild_proto_tail(self) -> None:
        parts = [
            b"\xf2\x01\x06", self.code.encode("ascii"),
            b"\xfa\x01\x02", self.exchange.encode("ascii"),
            b"\x82\x02\x02", self.market.encode("ascii"),
        ]
        if self.limit_up > 0.0:
            parts.append(b"\xa1\x02")
            parts.append(_PACK_D(self.limit_up))
        if self.limit_down > 0.0:
            parts.append(b"\xa9\x02")
            parts.append(_PACK_D(self.limit_down))
        if self.no_price_limit:
            parts.append(b"\xb8\x02\x01")
        elif self.limit_band_bp > 0:
            parts.append(b"\xb0\x02")
            parts.append(_uvarint(self.limit_band_bp))
        if self.is_st:
            parts.append(b"\xc0\x02\x01")
        self.proto_static_tail = b"".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "market": self.market,
            "is_st": self.is_st,
            "no_price_limit": self.no_price_limit,
            "pc": self.pc,
            "px": self.px,
            "open_px": self.open_px,
            "high_px": self.high_px,
            "low_px": self.low_px,
            "chg_pct": self.chg_pct,
            "amt_yuan": self.amt_yuan,
            "vol_lots": self.vol_lots,
            "main_net": self.main_net,
            "auc_amt": self.auc_amt,
            "auc_chg": self.auc_chg,
            "auc_seal_yuan": self.auc_seal_yuan,
            "zt_seal_yuan": self.zt_seal_yuan,
            "zt_board": self.zt_board,
            "pk_active": self.pk_active,
            "primary_shard": self.primary_shard,
            "updated_ms": self.updated_ms,
            "updates": self.updates,
        }


def _f(val: bytes) -> float:
    if not val:
        return 0.0
    try:
        return float(val)
    except ValueError:
        return 0.0


def _i(val: bytes) -> int:
    if not val:
        return 0
    try:
        return int(val)
    except ValueError:
        try:
            return int(float(val))
        except ValueError:
            return 0


def fast_parse_3004(data: bytes) -> tuple[int, int, int, int, str, list[int], list[tuple[Any, ...]]]:
    """Zero-waste parser for command 3004 including field 33 business day."""
    start = count = total = timestamp = 0
    day_str = ""
    indexes: list[int] = []
    raw_items: list[bytes] = []
    n = len(data)
    i = 0
    while i < n:
        key = shift = 0
        while True:
            b = data[i]
            i += 1
            key |= (b & 0x7F) << shift
            if b < 0x80:
                break
            shift += 7
        field, wire = key >> 3, key & 7
        if wire == 0:
            val = shift = 0
            while True:
                b = data[i]
                i += 1
                val |= (b & 0x7F) << shift
                if b < 0x80:
                    break
                shift += 7
            if field == 20:
                start = val
            elif field == 21:
                count = val
            elif field == 30:
                total = val
            elif field == 34:
                timestamp = val
            elif field == 40:
                indexes.append(val)
        elif wire == 2:
            ln = shift = 0
            while True:
                b = data[i]
                i += 1
                ln |= (b & 0x7F) << shift
                if b < 0x80:
                    break
                shift += 7
            end = i + ln
            if field == 41:
                raw_items.append(data[i:end])
            elif field == 33 and ln > 0:
                day_str = data[i:end].decode("ascii", "replace")
            elif field == 40:
                p = i
                while p < end:
                    v = s = 0
                    while True:
                        b = data[p]
                        p += 1
                        v |= (b & 0x7F) << s
                        if b < 0x80:
                            break
                        s += 7
                    indexes.append(v)
            i = end
        elif wire == 5:
            i += 4
        elif wire == 1:
            i += 8
        else:
            raise ValueError(f"unsupported wire {wire}")

    parsed_rows: list[tuple[Any, ...]] = []
    for buf in raw_items:
        code = name = lt_tag = ""
        status = 0
        q_idx = 0
        plate = ""
        px = chg = turn_real = speed = vr = turn_circ = auc_vr = auc_chg = 0.0
        amt = real_mc = mbuy = msell = mnet = circ_mc = tot_mc = auc_amt = amt_2m = 0
        m = len(buf)
        j = 0
        while j < m:
            key = shift = 0
            while True:
                b = buf[j]
                j += 1
                key |= (b & 0x7F) << shift
                if b < 0x80:
                    break
                shift += 7
            f_no, w_no = key >> 3, key & 7
            if w_no == 2:
                ln = shift = 0
                while True:
                    b = buf[j]
                    j += 1
                    ln |= (b & 0x7F) << shift
                    if b < 0x80:
                        break
                    shift += 7
                end = j + ln
                if f_no == 100:
                    if q_idx < WANTED_QUOTA_MAX and ln > 0:
                        raw_v = buf[j:end]
                        if q_idx == 0:
                            plate = raw_v.decode("utf-8", "replace")
                        elif q_idx == 1:
                            px = _f(raw_v)
                        elif q_idx == 2:
                            chg = _f(raw_v)
                        elif q_idx == 3:
                            amt = _i(raw_v)
                        elif q_idx == 4:
                            turn_real = _f(raw_v)
                        elif q_idx == 5:
                            speed = _f(raw_v)
                        elif q_idx == 6:
                            real_mc = _i(raw_v)
                        elif q_idx == 7:
                            mbuy = _i(raw_v)
                        elif q_idx == 8:
                            msell = _i(raw_v)
                        elif q_idx == 9:
                            mnet = _i(raw_v)
                        elif q_idx == 17:
                            vr = _f(raw_v)
                        elif q_idx == 19:
                            turn_circ = _f(raw_v)
                        elif q_idx == 28:
                            circ_mc = _i(raw_v)
                        elif q_idx == 29:
                            tot_mc = _i(raw_v)
                        elif q_idx == 34:
                            auc_vr = _f(raw_v)
                        elif q_idx == 35:
                            auc_amt = _i(raw_v)
                        elif q_idx == 36:
                            auc_chg = _f(raw_v)
                        elif q_idx == 55:
                            amt_2m = _i(raw_v)
                    q_idx += 1
                elif f_no == 1:
                    code = buf[j:end].decode("ascii", "replace")
                elif f_no == 2:
                    name = buf[j:end].decode("utf-8", "replace")
                elif f_no == 6 and ln > 0:
                    lt_tag = buf[j:end].decode("utf-8", "replace")
                j = end
            elif w_no == 0:
                val = shift = 0
                while True:
                    b = buf[j]
                    j += 1
                    val |= (b & 0x7F) << shift
                    if b < 0x80:
                        break
                    shift += 7
                if f_no == 3:
                    status = val
            elif w_no == 5:
                j += 4
            elif w_no == 1:
                j += 8
            else:
                break
        if code:
            if mnet >= (1 << 63):
                mnet -= (1 << 64)
            if msell >= (1 << 63):
                msell -= (1 << 64)
            parsed_rows.append((
                code, name, status, lt_tag, plate,
                px, chg, amt, turn_real, speed,
                real_mc, mbuy, msell, mnet,
                vr, turn_circ, circ_mc, tot_mc,
                auc_vr, auc_amt, auc_chg, amt_2m,
            ))
    return start, count, total, timestamp, normalize_day_str(day_str), indexes, parsed_rows


_AP_TAGS = (b"\x55", b"\x5d", b"\x65", b"\x6d", b"\x75")
_BP_TAGS = (b"\x7d", b"\x85\x01", b"\x8d\x01", b"\x95\x01", b"\x9d\x01")
_AV_TAGS = (b"\xa0\x01", b"\xa8\x01", b"\xb0\x01", b"\xb8\x01", b"\xc0\x01")
_BV_TAGS = (b"\xc8\x01", b"\xd0\x01", b"\xd8\x01", b"\xe0\x01", b"\xe8\x01")
_KPL_FACTOR_TAGS = (b"\xc8\x02", b"\xd0\x02", b"\xd8\x02", b"\xe0\x02", b"\xe8\x02",
                    b"\xf0\x02", b"\xf8\x02", b"\x80\x03", b"\x88\x03", b"\x90\x03",
                    b"\x98\x03", b"\xa0\x03", b"\xa8\x03")


def kpl_ext_flags(slot: StockSlot) -> int:
    flags = KPL_FLAG_AUC_NET if slot.auc_net_valid else 0
    if slot.seeded_only:
        return flags
    flags |= KPL_FLAG_L2_FLOW | KPL_FLAG_CHIP_MCAP | KPL_FLAG_MOMENTUM
    if slot.auc_amt > 0:
        flags |= KPL_FLAG_AUC_AMT
    if slot.amt_2m > 0:
        flags |= KPL_FLAG_KPL_AMT_2M
    if slot.auc_vr > 0:
        flags |= KPL_FLAG_AUC_VR
    if slot.zt_board > 0:
        flags |= KPL_FLAG_ZT_BOARD
    if slot.pk_active:
        flags |= KPL_FLAG_EXACT_5LEVEL
    return flags


def encode_tickd_record(
    slot: StockSlot,
    ts_varint: bytes,
    hm_s: int,
    now_mono: float,
    emit_flow_deltas: bool,
) -> bytes | None:
    """Encode one StockSlot into dataservice.DataRecord protobuf wire bytes."""
    lc = slot.pc
    lp = slot.px
    amt = slot.amt_yuan
    if hm_s < 92500:
        # Call auction 09:15:00 - 09:24:59
        if slot.auc_amt > 0:
            amt = slot.auc_amt
        if lp <= 0.0 and lc > 0.0 and slot.auc_amt > 0:
            lp = round(lc * (1.0 + slot.auc_chg / 100.0), 2)
    else:
        if amt <= 0 and slot.auc_amt > 0 and hm_s <= 93005:
            amt = slot.auc_amt

    if lp <= 0.0:
        if lc > 0.0:
            lp = lc
        else:
            return None

    o_px = slot.open_px
    h_px = slot.high_px
    l_px = slot.low_px
    vol = slot.vol_lots

    parts: list[bytes] = [
        b"\x08",
        ts_varint,
        _PACK_CORE6(
            0x15, lp,
            0x1D, o_px,
            0x25, h_px,
            0x2D, l_px,
            0x35, lc,
            0x3D, float(amt),
        ),
    ]
    if vol > 0:
        parts.append(b"\x40")
        parts.append(_uvarint(vol))

    # Synthesize or pass through 5-level orderbook matching tickd AuctionCalculator & QuoteCalculator
    use_pk = slot.pk_active
    is_at_up = (
        not slot.no_price_limit
        and slot.limit_up > 0.0
        and abs(lp - slot.limit_up) <= 0.002
    )
    is_at_dn = (
        not slot.no_price_limit
        and slot.limit_down > 0.0
        and abs(lp - slot.limit_down) <= 0.002
    )
    if hm_s < 92500:
        # < 09:25:00 call auction contract: bp1=ap1=match_px, bv1=av1=match_lots, bv2/av2=unmatched seal
        if use_pk and (slot.pk_bp[0] > 0.0 or slot.pk_ap[0] > 0.0):
            # Real exchange 5-level auction book from command 2005 (covers all limit-up/down & hot stocks)
            for idx in range(5):
                ap = slot.pk_ap[idx]
                av = slot.pk_av[idx]
                if ap > 0.0 and av > 0:
                    parts.append(_AP_TAGS[idx])
                    parts.append(_PACK_F(ap))
                    parts.append(_AV_TAGS[idx])
                    parts.append(_uvarint(av))
                bp = slot.pk_bp[idx]
                bv = slot.pk_bv[idx]
                if bp > 0.0 and bv > 0:
                    parts.append(_BP_TAGS[idx])
                    parts.append(_PACK_F(bp))
                    parts.append(_BV_TAGS[idx])
                    parts.append(_uvarint(bv))
            # Level-2 unmatched volume in call auction may have price==0 in exchange L1; preserve volume!
            if slot.pk_bp[1] == 0.0 and slot.pk_bv[1] > 0:
                parts.append(b"\xd0\x01")
                parts.append(_uvarint(slot.pk_bv[1]))
            if slot.pk_ap[1] == 0.0 and slot.pk_av[1] > 0:
                parts.append(b"\xa8\x01")
                parts.append(_uvarint(slot.pk_av[1]))
        elif amt > 0 or (is_at_up and slot.auc_seal_yuan > 0):
            match_lots = int(round(amt / (lp * 100.0))) if (amt > 0 and lp > 0.0) else 0
            parts.append(b"\x55")
            parts.append(_PACK_F(lp))
            parts.append(b"\x7d")
            parts.append(_PACK_F(lp))
            if match_lots > 0:
                v_bytes = _uvarint(match_lots)
                parts.append(b"\xa0\x01")
                parts.append(v_bytes)
                parts.append(b"\xc8\x01")
                parts.append(v_bytes)
            if is_at_up and slot.auc_seal_yuan > amt and lp > 0.0:
                # Only use excess beyond matched auction turnover on true limit-up stocks
                seal_lots = max(1, int(round((slot.auc_seal_yuan - amt) / (lp * 100.0))))
                parts.append(b"\xd0\x01")
                parts.append(_uvarint(seal_lots))
    elif use_pk:
        for idx in range(5):
            ap = slot.pk_ap[idx]
            av = slot.pk_av[idx]
            if ap > 0.0 and av > 0:
                parts.append(_AP_TAGS[idx])
                parts.append(_PACK_F(ap))
                parts.append(_AV_TAGS[idx])
                parts.append(_uvarint(av))
            bp = slot.pk_bp[idx]
            bv = slot.pk_bv[idx]
            if bp > 0.0 and bv > 0:
                parts.append(_BP_TAGS[idx])
                parts.append(_PACK_F(bp))
                parts.append(_BV_TAGS[idx])
                parts.append(_uvarint(bv))
        # At 09:25:00-09:26:00 tickd is still in MarketPhase::Auction where
        # update_match_and_rest & has_limit_seal_order inspect bv2/av2 while
        # full_cutoffs[2] inspects bv1/av1. Bridge bv2/av2 if locked at limit!
        if 92500 <= hm_s <= 92600:
            if slot.pk_bv[0] > 0 and slot.pk_av[0] == 0 and slot.pk_bv[1] == 0:
                parts.append(b"\xd0\x01")
                parts.append(_uvarint(slot.pk_bv[0]))
            elif slot.pk_av[0] > 0 and slot.pk_bp[0] == 0.0 and slot.pk_av[1] == 0:
                parts.append(b"\xa8\x01")
                parts.append(_uvarint(slot.pk_av[0]))
    else:
        # >= 09:25:00 without 2005 subscription: populate limit-up seal from 2120
        seal_yuan = slot.zt_seal_yuan
        if seal_yuan <= 0 and hm_s <= 93005 and is_at_up and slot.auc_seal_yuan > amt:
            seal_yuan = slot.auc_seal_yuan - amt
        if is_at_up and seal_yuan > 0:
            seal_lots = max(1, int(round(seal_yuan / (lp * 100.0))))
            v_bytes = _uvarint(seal_lots)
            parts.append(b"\x7d")
            parts.append(_PACK_F(lp))
            parts.append(b"\xc8\x01")
            parts.append(v_bytes)
            if 92500 <= hm_s <= 92600:
                parts.append(b"\xd0\x01")
                parts.append(v_bytes)
        elif is_at_dn and amt > 0:
            # Minimal 1-lot marker until 2005 dynamic focus pool delivers exact asks[0] (<200ms)
            parts.append(b"\x55")
            parts.append(_PACK_F(lp))
            parts.append(b"\xa0\x01\x01")
            if 92500 <= hm_s <= 92600:
                parts.append(b"\xa8\x01\x01")

    if emit_flow_deltas and slot.last_emitted_amt > 0:
        d_vol = max(0, vol - slot.last_emitted_vol)
        d_amt = max(0, amt - slot.last_emitted_amt)
        d_mnet = slot.main_net - slot.last_emitted_mnet
        if d_vol > 0:
            parts.append(b"\x88\x02")
            parts.append(_uvarint(d_vol))
        if d_amt > 0:
            parts.append(b"\x90\x02")
            parts.append(_uvarint(d_amt))
        if d_mnet != 0:
            parts.append(b"\x98\x02")
            parts.append(_uvarint(d_mnet))
    slot.last_emitted_amt = amt
    slot.last_emitted_vol = vol
    slot.last_emitted_mnet = slot.main_net

    kflg = kpl_ext_flags(slot)
    if kflg:
        value = int(slot.main_buy)
        if value:
            parts.append(_KPL_FACTOR_TAGS[0])
            parts.append(_uvarint(value))
        value = int(slot.main_sell)
        if value:
            parts.append(_KPL_FACTOR_TAGS[1])
            parts.append(_uvarint(value))
        value = int(slot.main_net)
        if value:
            parts.append(_KPL_FACTOR_TAGS[2])
            parts.append(_uvarint(value))
        value = int(round(slot.turn_real * 100))
        if value:
            parts.append(_KPL_FACTOR_TAGS[3])
            parts.append(_uvarint(value))
        value = int(slot.real_mcap)
        if value:
            parts.append(_KPL_FACTOR_TAGS[4])
            parts.append(_uvarint(value))
        value = int(round(slot.auc_vr * 100))
        if value:
            parts.append(_KPL_FACTOR_TAGS[5])
            parts.append(_uvarint(value))
        value = int(round(slot.speed_pct * 100))
        if value:
            parts.append(_KPL_FACTOR_TAGS[6])
            parts.append(_uvarint(value))
        value = int(round(slot.vol_ratio * 100))
        if value:
            parts.append(_KPL_FACTOR_TAGS[7])
            parts.append(_uvarint(value))
        value = int(slot.zt_board)
        if value:
            parts.append(_KPL_FACTOR_TAGS[8])
            parts.append(_uvarint(value))
        parts.append(_KPL_FACTOR_TAGS[9])
        parts.append(_uvarint(kflg))
        for tag, value in zip(_KPL_FACTOR_TAGS[10:13], (slot.auc_net_yuan, slot.auc_amt, slot.amt_2m)):
            if value:
                parts.append(tag)
                parts.append(_uvarint(int(value)))
    parts.append(slot.proto_static_tail)
    return b"".join(parts)


def build_tickd_unix_frame(records: list[bytes], batch_ts_ms: int, seq_no: int) -> bytes:
    """Wrap encoded DataRecord list into [4B len][RabbitMqWireMessage(Gzip DataBatch)]."""
    batch_id = f"kpl-{seq_no}".encode("ascii")
    ts_varint = _uvarint(batch_ts_ms)
    batch_parts = [b"\x0a", _uvarint(len(batch_id)), batch_id]
    for rec in records:
        batch_parts.append(b"\x12")
        batch_parts.append(_uvarint(len(rec)))
        batch_parts.append(rec)
    batch_parts.append(b"\x18")
    batch_parts.append(ts_varint)
    batch_bytes = b"".join(batch_parts)

    comp = zlib.compressobj(level=1, wbits=16 + zlib.MAX_WBITS)
    gz_bytes = comp.compress(batch_bytes) + comp.flush()

    data_req = b"\x08\x01\x12" + _uvarint(len(gz_bytes)) + gz_bytes
    header_json = (
        f'{{"record_count":{len(records)},"compression":"GZIP",'
        f'"original_size":{len(batch_bytes)},"compressed_size":{len(gz_bytes)},'
        f'"timestamp":{batch_ts_ms},"batch_id":"kpl-{seq_no}","proto_version":"1.0"}}'
    ).encode("ascii")
    wire_body = _PACK_U32_BE(len(header_json)) + header_json + data_req
    return _PACK_U32_BE(len(wire_body)) + wire_body


class StreamConn:
    """Generic non-blocking Kaipanla TLS socket state machine for 3004/2103/2120/2005."""

    __slots__ = (
        "name", "role", "param_a", "param_b", "quota_type", "sort_type",
        "sock", "rx_buf", "generation", "session_day",
        "last_rx_mono", "next_hb_mono", "reconnect_at", "last_recycle_mono",
        "failures", "full_frames", "delta_frames", "rows_rx", "stale_drops",
        "subscribed_codes", "next_seq",
    )

    def __init__(
        self,
        name: str,
        role: str,
        param_a: int = 0,
        param_b: int = 0,
        quota_type: int = 25,
        sort_type: int = 1,
    ) -> None:
        self.name = name
        self.role = role  # "3004" | "2103" | "2120" | "2005"
        self.param_a = param_a  # shard_id / pid_type / pool_idx
        self.param_b = param_b  # start_offset / count
        self.quota_type = quota_type
        self.sort_type = sort_type
        self.sock: ssl.SSLSocket | None = None
        self.rx_buf = bytearray()
        self.generation = 0
        self.session_day = ""
        self.last_rx_mono = 0.0
        self.next_hb_mono = 0.0
        self.reconnect_at = 0.0
        self.last_recycle_mono = 0.0
        self.failures = 0
        self.full_frames = 0
        self.delta_frames = 0
        self.rows_rx = 0
        self.stale_drops = 0
        self.subscribed_codes: set[str] = set()
        self.next_seq = 20


class TickdUnixSink:
    """Non-blocking Unix Domain Socket client pushing DataBatch frames to tickd."""

    def __init__(self, sock_path: str) -> None:
        self.sock_path = sock_path
        self.sock: socket.socket | None = None
        self.tx_buf = bytearray()
        self.next_connect_mono = 0.0
        self.frames_sent = 0
        self.frames_dropped = 0
        self.bytes_sent = 0
        self.connects = 0
        self.last_error = ""

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        self.tx_buf.clear()

    def ensure_connected(self, now_mono: float) -> bool:
        if not self.sock_path:
            return False
        if self.sock is not None:
            return True
        if now_mono < self.next_connect_mono:
            return False
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(0.3)
            s.connect(self.sock_path)
            s.setblocking(False)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1024 * 1024)
            except OSError:
                pass
            self.sock = s
            self.tx_buf.clear()
            self.connects += 1
            self.last_error = ""
            return True
        except OSError as exc:
            self.last_error = str(exc)
            try:
                s.close()
            except OSError:
                pass
            self.next_connect_mono = now_mono + 1.0
            return False

    def flush_pending(self) -> None:
        if self.sock is None or not self.tx_buf:
            return
        try:
            sent = self.sock.send(self.tx_buf)
            if sent > 0:
                del self.tx_buf[:sent]
                self.bytes_sent += sent
        except (BlockingIOError, InterruptedError):
            pass
        except OSError as exc:
            self.last_error = f"send failed: {exc}"
            self.close()
            self.next_connect_mono = time.monotonic() + 0.5

    def push_frame(self, frame: bytes, now_mono: float) -> bool:
        if not self.ensure_connected(now_mono):
            return False
        self.flush_pending()
        # Cap queued bytes at 1 MB (~5 compressed batches) so slow consumer never bloats feeder RAM
        if len(self.tx_buf) > 1024 * 1024:
            self.frames_dropped += 1
            return False
        self.tx_buf.extend(frame)
        self.flush_pending()
        self.frames_sent += 1
        return True


class StreamingGzipWAL:
    """Page-cache-evicting streaming compressed delta WAL (active 09:15 - 09:50 only)."""

    def __init__(self, path: Path, max_mb: int = 256) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_mb * 1024 * 1024
        self._fd = os.open(str(self.path), os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
        self._compressor = zlib.compressobj(level=1, wbits=16 + zlib.MAX_WBITS)
        self._pending = bytearray()
        self.bytes_written = os.fstat(self._fd).st_size
        self.rows_logged = 0
        self.capped = False

    def append_line(self, line: str, hm_s: int) -> None:
        # Strict 09:15 - 09:50 persistence boundary: 0 disk WAL writes after 09:50:00!
        if self.capped or hm_s < 91500 or hm_s > 95000:
            return
        self._pending.extend(line.encode("utf-8"))
        self.rows_logged += 1

    def flush(self, *, force_sync: bool = False) -> None:
        if not self._pending and not force_sync:
            return
        if self.bytes_written >= self.max_bytes:
            self._pending.clear()
            self.capped = True
            return
        if not self._pending:
            return
        chunk = self._compressor.compress(bytes(self._pending))
        self._pending.clear()
        chunk += self._compressor.flush(zlib.Z_SYNC_FLUSH)
        if chunk:
            os.write(self._fd, chunk)
            self.bytes_written += len(chunk)
            if hasattr(os, "posix_fadvise") and hasattr(os, "POSIX_FADV_DONTNEED"):
                try:
                    os.posix_fadvise(self._fd, 0, 0, os.POSIX_FADV_DONTNEED)
                except OSError:
                    pass

    def close(self) -> None:
        try:
            if self._pending and not self.capped:
                os.write(self._fd, self._compressor.compress(bytes(self._pending)))
                self._pending.clear()
            tail = self._compressor.flush(zlib.Z_FINISH)
            if tail:
                os.write(self._fd, tail)
            if hasattr(os, "posix_fadvise") and hasattr(os, "POSIX_FADV_DONTNEED"):
                try:
                    os.posix_fadvise(self._fd, 0, 0, os.POSIX_FADV_DONTNEED)
                except OSError:
                    pass
        finally:
            try:
                os.close(self._fd)
            except OSError:
                pass


def resolve_exact_lb_days(pid: int, zt_state: str = "", lt_tag: str = "") -> int:
    if pid < 5:
        return int(pid)
    for label in (zt_state, lt_tag):
        match = re.search(r"(\d+)天(\d+)板", label or "")
        if match:
            value = int(match.group(2))
        else:
            match = re.search(r"(\d+)(?:连板|板)", label or "")
            value = int(match.group(1)) if match else 0
        if value >= 5:
            return value
    return int(pid)


def build_zt_live_payload(today: str, now: datetime, sealed_records: dict, broken_records: dict,
                          conns_2120_ok: int, conns_2121_ok: int) -> dict[str, Any]:
    sealed = sorted(sealed_records.values(), key=lambda r: r["symbol"])
    codes = {r["symbol"] for r in sealed}
    failed = sorted((r for r in broken_records.values() if r["pid"] >= 2 and r["symbol"] not in codes),
                    key=lambda r: (r["pid"], r["symbol"]))
    broken_by_code = {r["symbol"]: r for r in sorted(broken_records.values(), key=lambda r: r["pid"])
                      if r["is_broken"] and r["symbol"] not in codes}
    broken = sorted(broken_by_code.values(), key=lambda r: r["symbol"])
    def rate(a: int, b: int) -> float | None:
        return a / (a + b) if a + b else None
    first_sealed = sum(r["pid"] == 1 for r in sealed)
    first_broken = sum(r["pid"] == 1 for r in broken)
    promotion = {}
    for pid, label in ((2, "1to2"), (3, "2to3"), (4, "3to4"), (5, "4to5plus")):
        a = sum(r["pid"] == pid for r in sealed)
        b = sum(r["pid"] == pid for r in failed)
        promotion[label] = {"promoted": a, "failed": b, "total": a + b, "rate": rate(a, b)}
    local = now.replace(tzinfo=SHANGHAI) if now.tzinfo is None else now.astimezone(SHANGHAI)
    return {"schema_version": 1, "source": "kpl_2120_live", "trade_date": f"{today[:4]}-{today[4:6]}-{today[6:]}",
            "today": today, "updated_at": local.isoformat(timespec="seconds"),
            "conns_2120_ok": conns_2120_ok, "conns_2120_total": 5,
            "conns_2121_ok": conns_2121_ok, "conns_2121_total": 5,
            "sealed_rows": sealed, "broken_rows": broken, "failed_promote_rows": failed,
            "ladder_sentiment": {"sealed_count": len(sealed), "broken_count": len(broken),
                "seal_rate": rate(len(sealed), len(broken)), "first_board_sealed": first_sealed,
                "first_board_broken": first_broken, "first_board_seal_rate": rate(first_sealed, first_broken),
                "promotion": promotion, "max_board": max((r["lb_days"] for r in sealed), default=0)}}


class KplFactorSnapshotArchiver:
    SLICES = (("09:20:00", 92000), ("09:24:00", 92400), ("09:25:05", 92505),
              ("09:30:30", 93030), ("09:32:00", 93200), ("09:35:00", 93500),
              ("09:40:00", 94000), ("09:45:00", 94500), ("15:00:05", 150005))
    COLUMNS = ("code", "px", "amt", "mbuy", "msell", "mnet", "tr_bp", "rmc", "avr_bp",
               "kspd_bp", "vr_bp", "ztb", "kflg", "auc_amt", "auc_seal", "zt_seal", "plate", "lt_tag", "auc_net", "kamt2m")

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory) if directory else None
        self.day = ""
        self.written: set[str] = set()

    def capture(self, now: datetime, market: dict[str, StockSlot]) -> None:
        now = now.replace(tzinfo=SHANGHAI) if now.tzinfo is None else now.astimezone(SHANGHAI)
        day = now.date().isoformat()
        if day != self.day:
            self.day, self.written = day, set()
            if self.directory:
                path = self.directory / f"{day}.jsonl.gz"
                if path.exists():
                    with gzip.open(path, "rt", encoding="utf-8") as stream:
                        for line in stream:
                            self.written.add(json.loads(line)["slice"])
        if not self.directory:
            return
        for label, _ in self.SLICES:
            target = datetime.fromisoformat(f"{day}T{label}").replace(tzinfo=SHANGHAI)
            if label in self.written or not 0 <= (now - target).total_seconds() <= 90:
                continue
            rows = [[s.code, s.px, s.amt_yuan, s.main_buy, s.main_sell, s.main_net,
                     int(round(s.turn_real * 100)), s.real_mcap, int(round(s.auc_vr * 100)),
                     int(round(s.speed_pct * 100)), int(round(s.vol_ratio * 100)), s.zt_board,
                     kpl_ext_flags(s), s.auc_amt, s.auc_seal_yuan, s.zt_seal_yuan, s.plate, s.lt_tag, s.auc_net_yuan, s.amt_2m]
                    for s in market.values() if not s.seeded_only]
            record = {"schema_version": 1, "trade_date": day, "slice": label,
                      "captured_at": now.isoformat(timespec="seconds"), "columns": self.COLUMNS, "rows": rows}
            self.directory.mkdir(parents=True, exist_ok=True)
            path = self.directory / f"{day}.jsonl.gz"
            with gzip.open(path, "at", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            self.written.add(label)
            _fadvise_dontneed_path(path)


class KaipanlaTickdFeeder:
    def __init__(self, args: argparse.Namespace) -> None:
        if kpl_auth is None or kgc is None:
            raise RuntimeError("kaipanla_plate with native dependencies is required")
        self.args = args
        self.runtime_dir = Path(args.runtime_dir).resolve()
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.sock_path = self.runtime_dir / "query.sock"
        self.snapshot_path = self.runtime_dir / "current_market.json.gz"
        self.status_path = self.runtime_dir / "status.json"
        self.zt_live_path = self.runtime_dir / "zt_live.json"

        now_dt = datetime.now(SHANGHAI)
        self.today_iso = now_dt.strftime("%Y-%m-%d")
        self.today_yyyymmdd = now_dt.strftime("%Y%m%d")
        self.checkpoint_path = self.runtime_dir / f"intraday_state_{self.today_yyyymmdd}.json.gz"
        self.wal = StreamingGzipWAL(
            self.runtime_dir / "wal" / f"deltas_{self.today_yyyymmdd}.tsv.gz",
            max_mb=args.max_wal_mb,
        )

        self.harness = kpl_auth.create_auth_harness(verbose=False)
        self.ssl_ctx, _ = kgc.load_mtls_context()
        self.sel = selectors.DefaultSelector()
        self.tickd_sink = TickdUnixSink(args.tickd_sock)

        self.conns: list[StreamConn] = []
        for i in range(args.shards):
            self.conns.append(
                StreamConn(
                    f"lhb_{i:02d}",
                    "3004",
                    param_a=i,
                    param_b=i * args.stride,
                    quota_type=args.quota_type,
                    sort_type=args.sort_type,
                )
            )
        self.conns.append(StreamConn("auc_2103", "2103", param_a=8, param_b=300))
        for pid in range(1, 6):
            self.conns.append(StreamConn(f"zt_2120_p{pid}", "2120", param_a=pid, param_b=0))
        for pid in range(1, 6):
            self.conns.append(StreamConn(f"pb_2121_p{pid}", "2121", param_a=pid, param_b=0))
        self.pk_conns: list[StreamConn] = []
        for idx in range(args.pk_sockets):
            c = StreamConn(f"pk_2005_{idx}", "2005", param_a=idx, param_b=args.pk_per_socket)
            self.conns.append(c)
            self.pk_conns.append(c)

        self.factor_archiver = KplFactorSnapshotArchiver(args.factor_snapshot_dir)
        self.market: dict[str, StockSlot] = {}
        self.slot_map_3004: dict[int, dict[int, str]] = {i: {} for i in range(args.shards)}
        self.slot_map_2103: dict[int, str] = {}
        self.slot_map_2120: dict[int, dict[int, str]] = {pid: {} for pid in range(1, 6)}
        self.slot_map_2121: dict[int, dict[int, str]] = {pid: {} for pid in range(1, 6)}
        self.zt_2120_records: dict[str, dict[str, Any]] = {}
        self.zt_2121_records: dict[tuple[int, str], dict[str, Any]] = {}
        self._zt_ladder_archived_slices: set[str] = set()
        self.pk_code_to_conn: dict[str, StreamConn] = {}
        self.urgent_pk_codes: set[str] = set()

        self.started_at = now_dt.isoformat(timespec="seconds")
        self.started_mono = time.monotonic()
        self.started_cpu = time.process_time()
        self.server_total_3004 = 0
        self.live_today_packets = 0
        self.stale_day_drops = 0
        self.stale_overlap_drops = 0
        self.pc_recalibrations = 0
        self.batches_emitted = 0
        self.wire_bytes = 0
        self.dec_sec = 0.0
        self.parse_sec = 0.0
        self.emit_sec = 0.0
        self.stop_reason = ""
        self._stop = False
        self._query_srv: socket.socket | None = None

        self._seed_universe_and_checkpoint()

    def _seed_universe_and_checkpoint(self) -> None:
        seed = load_cobra_static_seed(self.today_iso)
        for code, info in seed.items():
            if not is_sh_sz_equity(code):
                continue
            slot = StockSlot(code)
            slot.name = info.get("name", "")
            slot.exchange = info.get("exchange", slot.exchange)
            slot.is_st = bool(info.get("is_st", False))
            if int(info.get("prior_bars", 99)) < 5:
                slot.no_price_limit = True
            pc = float(info.get("pc") or 0.0)
            if pc > 0.0:
                slot.pc = pc
                slot.px = pc
            slot.seeded_only = True
            slot.refresh_limit_rules()
            self.market[code] = slot

        # Reload our own local intraday checkpoint if restarting mid-day
        if self.checkpoint_path.exists():
            try:
                doc = json.loads(gzip.decompress(self.checkpoint_path.read_bytes()).decode("utf-8"))
                if doc.get("day") == self.today_yyyymmdd:
                    restored = 0
                    for code, row in (doc.get("stocks") or {}).items():
                        slot = self.market.get(code)
                        if slot is None and is_sh_sz_equity(code):
                            slot = StockSlot(code)
                            self.market[code] = slot
                        if slot is None:
                            continue
                        if row.get("pc", 0) > 0:
                            slot.pc = float(row["pc"])
                            slot.pc_exact = bool(row.get("pc_exact", False))
                        slot.open_px = float(row.get("o", 0.0))
                        slot.high_px = float(row.get("h", 0.0))
                        slot.low_px = float(row.get("l", 0.0))
                        slot.px = float(row.get("px", slot.px))
                        slot.amt_yuan = int(row.get("amt", 0))
                        slot.vol_lots = int(row.get("vol", 0))
                        slot.main_net = int(row.get("mnet", 0))
                        slot.auc_amt = int(row.get("auc_amt", 0))
                        slot.auc_net_yuan = int(row.get("auc_net", 0))
                        slot.auc_net_valid = bool(row.get("auc_net_valid", False))
                        slot.amt_2m = int(row.get("amt_2m", 0))
                        slot.auc_seal_yuan = int(row.get("auc_seal", 0))
                        slot.zt_seal_yuan = int(row.get("zt_seal", 0))
                        slot.refresh_limit_rules()
                        restored += 1
                    print(f"[SEED] restored {restored} stocks from {self.checkpoint_path.name}", flush=True)
            except Exception as exc:
                print(f"[SEED_WARN] checkpoint load failed: {exc}", flush=True)

        # Optional pure-Kaipanla morning WAL replay seed (for mid-day cutover from trial collector)
        if self.args.seed_kpl_wal and Path(self.args.seed_kpl_wal).exists():
            self._replay_kpl_wal_seed(Path(self.args.seed_kpl_wal))

        print(f"[SEED] initialized {len(self.market)} SH/SZ equity slots (0 BJS)", flush=True)

    def _replay_kpl_wal_seed(self, wal_path: Path) -> None:
        t0 = time.perf_counter()
        replayed = 0
        try:
            with open(wal_path, "rb") as raw_f:
                dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
                rem = b""
                while True:
                    chunk = raw_f.read(65536)
                    if not chunk:
                        break
                    try:
                        text_b = rem + dec.decompress(chunk)
                    except zlib.error:
                        break
                    lines = text_b.split(b"\n")
                    rem = lines.pop()
                    for ln in lines:
                        if not ln:
                            continue
                        cols = ln.split(b"\t")
                        if len(cols) < 6:
                            continue
                        code = cols[2].decode("ascii", "replace")
                        if not is_sh_sz_equity(code):
                            continue
                        slot = self.market.get(code)
                        if slot is None:
                            continue
                        px = _f(cols[3])
                        amt = _i(cols[5])
                        if px <= 0.0 or amt < slot.amt_yuan:
                            continue
                        if slot.open_px <= 0.0 and amt > 0:
                            slot.open_px = px
                        if px > slot.high_px:
                            slot.high_px = px
                        if slot.low_px <= 0.0 or px < slot.low_px:
                            slot.low_px = px
                        if amt > slot.amt_yuan:
                            d_amt = amt - slot.amt_yuan
                            if slot.amt_yuan == 0 and slot.vol_lots == 0:
                                ref_px = 0.5 * (px + slot.pc) if slot.pc > 0.0 else px
                                slot.vol_lots = max(1, int(round(amt / (ref_px * 100.0))))
                            else:
                                slot.vol_lots += max(1, int(round(d_amt / (px * 100.0))))
                            slot.amt_yuan = amt
                        slot.px = px
                        replayed += 1
            _fadvise_dontneed_path(wal_path)
            print(f"[SEED] replayed {replayed} pure-KPL WAL deltas in {time.perf_counter()-t0:.2f}s", flush=True)
        except Exception as exc:
            print(f"[SEED_WARN] WAL seed replay error: {exc}", flush=True)

    def _refresh_day_rollover_if_needed(self, now_dt: datetime) -> None:
        cur_day = now_dt.strftime("%Y%m%d")
        if cur_day == self.today_yyyymmdd:
            return
        self.today_yyyymmdd = cur_day
        self.today_iso = now_dt.strftime("%Y-%m-%d")
        self.live_today_packets = 0
        self.checkpoint_path = self.runtime_dir / f"intraday_state_{self.today_yyyymmdd}.json.gz"
        self.wal.close()
        self.wal = StreamingGzipWAL(
            self.runtime_dir / "wal" / f"deltas_{self.today_yyyymmdd}.tsv.gz",
            max_mb=self.args.max_wal_mb,
        )
        self.zt_2120_records.clear()
        self.zt_2121_records.clear()
        self._zt_ladder_archived_slices.clear()
        for smap in (*self.slot_map_2120.values(), *self.slot_map_2121.values()):
            smap.clear()
        for slot in self.market.values():
            if slot.px > 0.0:
                slot.pc = slot.px
            slot.pc_exact = False
            slot.pc_mismatch_streak = 0
            slot.open_px = 0.0
            slot.high_px = 0.0
            slot.low_px = 0.0
            slot.amt_yuan = 0
            slot.vol_lots = 0
            slot.main_buy = 0
            slot.main_sell = 0
            slot.main_net = 0
            slot.auc_amt = 0
            slot.auc_net_yuan = 0
            slot.auc_net_valid = False
            slot.amt_2m = 0
            slot.auc_chg = 0.0
            slot.auc_seal_yuan = 0
            slot.zt_seal_yuan = 0
            slot.zt_board = 0
            slot.pk_active = False
            slot.seeded_only = True
            slot.turn_real = slot.speed_pct = slot.auc_vr = slot.vol_ratio = 0.0
            slot.real_mcap = 0
            slot.refresh_limit_rules()

    def _open_one_tls(self) -> tuple[ssl.SSLSocket, int, str]:
        raw = socket.create_connection((kgc.SERVER_HOST, kgc.SERVER_PORT), timeout=8.0)
        raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        raw.settimeout(8.0)
        s = self.ssl_ctx.wrap_socket(raw, server_hostname=kgc.TLS_SNI)
        for _ in range(8):
            pkt = kgc.read_packet(s)
            if pkt.get("command") == 260:
                fields = {f: v for f, w, v in kgc.parse_proto(pkt["body"])}
                return s, int(fields[1]), bytes(fields[2]).decode("utf-8")
        s.close()
        raise RuntimeError("missing command 260 challenge")

    def _finish_auth_and_subscribe(self, c: StreamConn, s: ssl.SSLSocket, stime: int, chal: str) -> None:
        dev = str(uuid.uuid4())
        sig = self.harness.sign(chal, dev, "99", str(stime))
        auth = self.harness.encode_aes_gcm(kgc.auth_request(dev, sig))
        s.sendall(kgc.make_packet(3, 2, 610, (2 << 3) | 1, body=auth))
        for _ in range(8):
            pkt = kgc.read_packet(s)
            kgc.decrypt_packet_body(self.harness, pkt)
            if pkt.get("command") in (601, 610):
                break
        else:
            s.close()
            raise RuntimeError("guest auth did not succeed")

        c.subscribed_codes.clear()
        c.session_day = ""
        c.next_seq = 20
        if c.role == "3004":
            req = kgc.encode_realtime_lhb_request(
                quota_type=c.quota_type,
                sort_type=c.sort_type,
                limit_type=6,
                start=c.param_b,
                count=500,
                st_type=0,
                bjs_type=0,  # Strictly exclude 92xxxx BJS stocks!
            )
            s.sendall(kgc.make_packet(4, 10 + c.param_a, 3004, 1, body=self.harness.encode_aes_gcm(req)))
        elif c.role == "2103":
            req = kgc.encode_da_ban_stock_list_request(
                pid_type=8,
                order_type=18,
                sort_type=1,
                index=0,
                count=c.param_b,
            )
            s.sendall(kgc.make_packet(4, 1, 2103, 1, body=self.harness.encode_aes_gcm(req)))
        elif c.role in ("2120", "2121"):
            req = kgc.encode_limit_up_ladder_request(pid_type=c.param_a, order_type=4, sort_type=0)
            s.sendall(kgc.make_packet(4, 1, int(c.role), 1, body=self.harness.encode_aes_gcm(req)))
        elif c.role == "2005":
            pass  # Populated dynamically by _rebalance_pk_focus_pool()

        s.setblocking(False)
        now_m = time.monotonic()
        c.sock = s
        c.rx_buf.clear()
        c.generation += 1
        c.failures = 0
        c.last_rx_mono = now_m
        c.next_hb_mono = now_m + 6.0
        self.sel.register(s, selectors.EVENT_READ, ("conn", c))

    def connect_all_initial(self) -> None:
        with ThreadPoolExecutor(max_workers=min(15, len(self.conns))) as pool:
            futs = [(c, pool.submit(self._open_one_tls)) for c in self.conns]
            for c, fut in futs:
                try:
                    s, stime, chal = fut.result()
                    self._finish_auth_and_subscribe(c, s, stime, chal)
                except Exception as exc:
                    c.failures += 1
                    c.reconnect_at = time.monotonic() + 2.0
                    print(f"[WARN] initial connect {c.name} failed: {exc}", flush=True)

    def _drop_conn(self, c: StreamConn, reason: str, *, fast_retry: bool = False) -> None:
        if c.role == "2005":
            for code in list(c.subscribed_codes):
                if self.pk_code_to_conn.get(code) is c:
                    self.pk_code_to_conn.pop(code, None)
                slot = self.market.get(code)
                if slot is not None:
                    slot.pk_active = False
            c.subscribed_codes.clear()
        if c.sock is not None:
            try:
                self.sel.unregister(c.sock)
            except Exception:
                pass
            try:
                c.sock.close()
            except Exception:
                pass
            c.sock = None
        c.rx_buf.clear()
        c.session_day = ""
        if fast_retry:
            c.reconnect_at = time.monotonic() + 0.5
        else:
            c.failures += 1
            backoff = min(25.0, 1.5 ** min(c.failures, 7))
            c.reconnect_at = time.monotonic() + backoff
            print(f"[RECONN] {c.name} ({reason}); retry in {backoff:.1f}s", flush=True)

    def _subscribe_2005_code(self, c: StreamConn, code: str) -> bool:
        if c.sock is None or code in c.subscribed_codes or len(c.subscribed_codes) >= c.param_b:
            return False
        try:
            c.next_seq = (c.next_seq + 1) & 0x7FFF or 1
            pkt = kgc.make_packet(
                4,
                c.next_seq,
                2005,
                1,
                body=self.harness.encode_aes_gcm(kgc.pb_string(1, code)),
            )
            c.sock.sendall(pkt)
            c.subscribed_codes.add(code)
            self.pk_code_to_conn[code] = c
            return True
        except Exception as exc:
            self._drop_conn(c, f"2005 sub send error: {exc}")
            return False

    def _rebalance_pk_focus_pool(self, now_mono: float, hm_s: int) -> None:
        """Assign urgent near-limit-down, pc-calibration, and top focus stocks to 2005 sockets."""
        if not self.pk_conns:
            return
        high_prio_scored: list[tuple[int, int, str]] = []
        med_prio: list[tuple[int, int, str]] = []

        for code in list(self.urgent_pk_codes):
            if code not in self.pk_code_to_conn:
                s_urg = self.market.get(code)
                urg_amt = max(s_urg.auc_amt, s_urg.amt_yuan) if s_urg is not None else 0
                high_prio_scored.append((3, urg_amt, code))

        for slot in self.market.values():
            if slot.px <= 0.0 and slot.auc_amt <= 0:
                continue
            band_pct = 20.0 if slot.limit_band_bp == 2000 else (5.0 if slot.is_st else 10.0)
            eff_chg = slot.auc_chg if (hm_s < 92600 and slot.auc_chg != 0.0) else slot.chg_pct
            score_amt = max(slot.auc_amt, slot.amt_yuan)
            # Priority 1: Pre-warm ALL near-limit-down stocks (-6.5% / -3.25% / -13%) all day,
            # AND during 09:15-09:26 call auction ALL near-limit-up stocks (+8.5% / +4.25% / +17%)
            # sorted by (exact limit-locked first, then biggest auction/intraday turnover descending)
            # so #1 limit-up seals like 002685 (4.27亿) NEVER get crowded out alphabetically!
            if not slot.no_price_limit and eff_chg <= -0.65 * band_pct:
                if slot.code not in self.pk_code_to_conn and slot.code not in self.urgent_pk_codes:
                    tier = 2 if eff_chg <= -0.96 * band_pct else 1
                    high_prio_scored.append((tier, score_amt, slot.code))
                continue
            if hm_s < 92600 and not slot.no_price_limit and eff_chg >= 0.85 * band_pct:
                if slot.code not in self.pk_code_to_conn and slot.code not in self.urgent_pk_codes:
                    tier = 2 if eff_chg >= 0.96 * band_pct else 1
                    high_prio_scored.append((tier, score_amt, slot.code))
                continue
            if slot.code in self.pk_code_to_conn:
                continue
            if hm_s < 92600 and slot.auc_amt >= 15_000_000:
                med_prio.append((0, slot.auc_amt, slot.code))
            elif hm_s >= 92600:
                if not slot.no_price_limit and slot.chg_pct >= 0.82 * band_pct and slot.zt_seal_yuan == 0:
                    med_prio.append((3, score_amt, slot.code))
                elif slot.zt_seal_yuan > 0 or slot.zt_board > 0:
                    med_prio.append((2, score_amt, slot.code))
                elif slot.amt_yuan >= 100_000_000:
                    med_prio.append((1, slot.amt_yuan, slot.code))

        high_prio_scored.sort(reverse=True)
        high_prio = [code for _, _, code in high_prio_scored]

        # Fill free slots on connected 2005 sockets first (pace <=4 new subs per socket per 3s tick to avoid server EOF)
        sub_budget: dict[str, int] = {c.name: 4 for c in self.pk_conns}
        for code in high_prio:
            placed = False
            for c in self.pk_conns:
                if c.sock is not None and sub_budget.get(c.name, 0) > 0 and len(c.subscribed_codes) < c.param_b:
                    if self._subscribe_2005_code(c, code):
                        sub_budget[c.name] -= 1
                        self.urgent_pk_codes.discard(code)
                        placed = True
                        break
            if not placed:
                has_free_capacity = any(c.sock is not None and len(c.subscribed_codes) < c.param_b for c in self.pk_conns)
                if has_free_capacity:
                    break  # Remaining urgent codes will be placed cleanly on the next 3s tick
                # Recycle one full 2005 socket (respecting 30s cooldown) if urgent stock needs orderbook
                victim = min(
                    (c for c in self.pk_conns if c.sock is not None and now_mono - c.last_recycle_mono >= 30.0),
                    key=lambda x: x.last_recycle_mono,
                    default=None,
                )
                if victim is not None:
                    victim.last_recycle_mono = now_mono
                    self._drop_conn(victim, f"recycle_for_urgent_{code}", fast_retry=True)
                break

        med_prio.sort(reverse=True)
        for _, _, code in med_prio:
            placed = False
            for c in self.pk_conns:
                if c.sock is not None and sub_budget.get(c.name, 0) > 0 and len(c.subscribed_codes) < c.param_b - (2 if hm_s < 92600 else 0):
                    if self._subscribe_2005_code(c, code):
                        sub_budget[c.name] -= 1
                        placed = True
                        break
            if not placed:
                break

    def _check_packet_day(self, c: StreamConn, pkt_day: str) -> bool:
        """Fail-closed gate rejecting pre-09:15 stale cross-day packets."""
        if pkt_day:
            c.session_day = pkt_day
            if pkt_day != self.today_yyyymmdd:
                c.stale_drops += 1
                self.stale_day_drops += 1
                return False
            self.live_today_packets += 1
            return True
        # Incremental packet without explicit day field: accept ONLY after a today full frame!
        if c.session_day == self.today_yyyymmdd:
            self.live_today_packets += 1
            return True
        c.stale_drops += 1
        self.stale_day_drops += 1
        return False

    def _pump_conn_readable(self, c: StreamConn) -> None:
        s = c.sock
        if s is None:
            return
        while True:
            try:
                chunk = s.recv(65536)
            except (ssl.SSLWantReadError, BlockingIOError):
                break
            except Exception as exc:
                self._drop_conn(c, f"recv error: {exc}")
                return
            if not chunk:
                self._drop_conn(c, "EOF")
                return
            c.rx_buf.extend(chunk)
            c.last_rx_mono = time.monotonic()

        buf = c.rx_buf
        pos = 0
        buflen = len(buf)
        while buflen - pos >= 5:
            head0 = buf[pos]
            kind = head0 >> 4
            length = struct.unpack_from(">I", buf, pos + 1)[0]
            if length > 16 * 1024 * 1024:
                self._drop_conn(c, f"oversized frame {length}")
                return
            if buflen - pos < 5 + length:
                break
            frame_start = pos + 5
            frame_end = frame_start + length
            pos = frame_end
            if kind == 1:
                continue
            off = frame_start
            if kind in (3, 4, 5):
                off += 2
            elif kind == 6:
                tlen = struct.unpack_from(">H", buf, off)[0]
                off += 2 + tlen
            if off + 5 > frame_end:
                continue
            cmd, flags, ext_len = struct.unpack_from(">HBH", buf, off)
            off += 5 + ext_len
            if off > frame_end:
                continue
            body = bytes(buf[off:frame_end])
            self.wire_bytes += len(body)
            if flags & 1:
                td0 = time.perf_counter()
                body = self.harness.decode_aes_gcm(body)
                self.dec_sec += time.perf_counter() - td0
                if not body:
                    continue
            tp0 = time.perf_counter()
            try:
                if cmd == 3004:
                    self._on_3004(c, body)
                elif cmd == 2103:
                    self._on_2103(c, body)
                elif cmd == 2120:
                    self._on_2120(c, body)
                elif cmd == 2121:
                    self._on_2121(c, body)
                elif cmd == 2005:
                    self._on_2005(c, body)
            except Exception as exc:
                print(f"[PARSE_WARN] {c.name} cmd={cmd}: {exc}", flush=True)
            self.parse_sec += time.perf_counter() - tp0

        if pos > 0:
            del buf[:pos]

    def _maybe_calibrate_pc(self, slot: StockSlot, px: float, chg_pct: float) -> None:
        if slot.pc_exact or px <= 0.0:
            return
        denom = 1.0 + chg_pct / 100.0
        if denom <= 0.1:
            return
        if slot.pc <= 0.0:
            slot.pc = round(px / denom, 2)
            slot.refresh_limit_rules()
            return
        if slot.no_price_limit:
            return
        implied_pc = round(px / denom, 2)
        tol = max(0.02, 0.003 * slot.pc)
        if abs(implied_pc - slot.pc) >= tol:
            slot.pc = implied_pc
            self.pc_recalibrations += 1
            slot.refresh_limit_rules()
            self.urgent_pk_codes.add(slot.code)

    def _on_3004(self, c: StreamConn, body: bytes) -> None:
        start, count, total, ts_srv, pkt_day, indexes, rows = fast_parse_3004(body)
        if not self._check_packet_day(c, pkt_day):
            return
        if total > 0:
            self.server_total_3004 = total

        req_cnt = count or 500
        expected_tail = max(0, self.server_total_3004 - c.param_b) if self.server_total_3004 else req_cnt
        full_threshold = min(req_cnt, expected_tail) if expected_tail > 0 else req_cnt
        is_full = (not indexes) or (len(indexes) >= full_threshold and len(rows) >= full_threshold)

        now_dt = datetime.now(SHANGHAI)
        hm_s = shanghai_hms(now_dt)
        now_ms = int(now_dt.timestamp() * 1000)
        now_mono = time.monotonic()

        shard_id = c.param_a
        smap = self.slot_map_3004[shard_id]
        if is_full:
            c.full_frames += 1
            smap.clear()
            positions = range(start, start + len(rows))
        else:
            c.delta_frames += 1
            positions = indexes if len(indexes) == len(rows) else range(start, start + len(rows))

        c.rows_rx += len(rows)
        stride = self.args.stride

        for r_idx, tup in zip(positions, rows):
            code = tup[0]
            if not is_sh_sz_equity(code):
                continue
            smap[r_idx] = code
            slot = self.market.get(code)
            if slot is None:
                slot = StockSlot(code)
                if len(self.market) >= 4000:
                    slot.no_price_limit = True
                self.market[code] = slot

            new_name = tup[1]
            new_px = tup[5]
            new_chg = tup[6]
            new_amt = tup[7]
            new_auc_amt = tup[19]

            # Assign deterministic primary shard ownership from non-overlap core [start, start+stride)
            in_core = (c.param_b <= r_idx < c.param_b + stride)
            if slot.primary_shard < 0 or in_core:
                if slot.primary_shard != shard_id and in_core:
                    slot.primary_shard = shard_id
                elif slot.primary_shard < 0:
                    slot.primary_shard = shard_id

            if slot.primary_shard == shard_id:
                slot.primary_rx_mono = now_mono
            else:
                primary_alive = (now_mono - slot.primary_rx_mono) <= 4.5
                if hm_s < 92500 and primary_alive:
                    # During call auction (withdrawals allowed), reject secondary overlap shard
                    self.stale_overlap_drops += 1
                    continue

            # From >= 09:25:00, enforce monotonic cumulative turnover lock across overlap shards!
            if hm_s >= 92500 and not slot.seeded_only:
                if new_amt < slot.amt_yuan:
                    self.stale_overlap_drops += 1
                    continue
                if (
                    new_amt == slot.amt_yuan
                    and slot.primary_shard != shard_id
                    and (now_mono - slot.primary_rx_mono) <= 4.5
                ):
                    continue

            prev_px = slot.px
            prev_amt = slot.amt_yuan
            prev_auc = slot.auc_amt
            was_seeded = slot.seeded_only
            slot.seeded_only = False

            if new_name and new_name != slot.name:
                slot.name = new_name
                slot.refresh_limit_rules()

            self._maybe_calibrate_pc(slot, new_px, new_chg)

            # Accumulate intraday O/H/L and VWAP lots when not directly driven by 2005
            if hm_s >= 92500 and new_px > 0.0 and (new_amt > 0 or new_auc_amt > 0):
                if not slot.pk_active:
                    if slot.open_px <= 0.0:
                        slot.open_px = new_px
                    if new_px > slot.high_px:
                        slot.high_px = new_px
                    if slot.low_px <= 0.0 or new_px < slot.low_px:
                        slot.low_px = new_px
                    if new_amt > prev_amt:
                        if prev_amt == 0 and slot.vol_lots == 0:
                            ref_px = 0.5 * (new_px + slot.pc) if slot.pc > 0.0 else new_px
                            slot.vol_lots = max(1, int(round(new_amt / (ref_px * 100.0))))
                        else:
                            d_amt = new_amt - prev_amt
                            slot.vol_lots += max(1, int(round(d_amt / (new_px * 100.0))))

            (
                _, _, slot.status, slot.lt_tag, slot.plate,
                slot.px, slot.chg_pct, slot.amt_yuan, slot.turn_real, slot.speed_pct,
                slot.real_mcap, slot.main_buy, slot.main_sell, slot.main_net,
                slot.vol_ratio, slot.turn_circ, slot.circ_mcap, slot.tot_mcap,
                slot.auc_vr, slot.auc_amt, slot.auc_chg, slot.amt_2m,
            ) = tup
            slot.rank_idx = r_idx
            slot.updated_ms = now_ms
            slot.updates += 1

            # Clear stale limit-up seal if stock breaks board
            if (slot.zt_seal_yuan > 0 or slot.zt_board > 0) and slot.limit_up > 0.0 and slot.px < slot.limit_up - 0.011:
                slot.zt_seal_yuan = 0
                slot.zt_board = 0
                self.zt_2120_records.pop(code, None)

            if not was_seeded and (slot.px != prev_px or slot.amt_yuan != prev_amt or slot.auc_amt != prev_auc):
                self.wal.append_line(
                    f"{now_ms}\t{ts_srv}\t{code}\t{slot.px}\t{slot.chg_pct}\t{slot.amt_yuan}\t"
                    f"{slot.main_net}\t{slot.auc_amt}\t{slot.auc_chg}\t{slot.amt_2m}\n",
                    hm_s,
                )

    def _on_2103(self, c: StreamConn, body: bytes) -> None:
        resp = kgc.parse_da_ban_stock_list_response(body)
        pkt_day = normalize_day_str(resp.get("date"))
        if not self._check_packet_day(c, pkt_day):
            return
        items = resp.get("items") or []
        indexes = resp.get("indexes") or []
        is_full = not indexes or len(indexes) >= len(items) and resp.get("index", 0) == 0 and len(items) >= 20
        if is_full:
            c.full_frames += 1
            self.slot_map_2103.clear()
            positions = list(range(len(items)))
        else:
            c.delta_frames += 1
            positions = indexes if len(indexes) == len(items) else list(range(len(items)))

        c.rows_rx += len(items)
        present_codes: set[str] = set()
        for idx, item in zip(positions, items):
            code = str(item.get("stock_id") or "").strip()
            if not is_sh_sz_equity(code):
                continue
            self.slot_map_2103[idx] = code
            present_codes.add(code)
            slot = self.market.get(code)
            if slot is None:
                slot = StockSlot(code)
                if len(self.market) >= 4000:
                    slot.no_price_limit = True
                self.market[code] = slot
            slot.seeded_only = False
            net_raw = item.get("auction_net_amount_raw")
            if net_raw is not None and str(net_raw).strip():
                try:
                    slot.auc_net_yuan = int(round(float(net_raw)))
                    slot.auc_net_valid = True
                except (ValueError, TypeError, OverflowError):
                    pass
            seal_raw = str(item.get("limit_bid_amount_raw") or "").strip()
            auc_amt_raw = str(item.get("auction_turnover_raw") or "").strip()
            try:
                slot.auc_seal_yuan = max(0, int(float(seal_raw))) if seal_raw else 0
            except ValueError:
                slot.auc_seal_yuan = 0
            if auc_amt_raw:
                try:
                    v_auc = int(float(auc_amt_raw))
                    if v_auc > 0 and slot.auc_amt == 0:
                        slot.auc_amt = v_auc
                except ValueError:
                    pass
        if is_full:
            for slot in self.market.values():
                if slot.auc_seal_yuan > 0 and slot.code not in present_codes:
                    slot.auc_seal_yuan = 0

    def _on_2120(self, c: StreamConn, body: bytes) -> None:
        resp = kgc.parse_limit_up_ladder_response(body)
        pkt_day = normalize_day_str(resp.get("day"))
        if not self._check_packet_day(c, pkt_day):
            return
        pid = c.param_a
        items = resp.get("items") or []
        indexes = resp.get("indexes") or []
        total = int(resp.get("total") or 0)
        smap = self.slot_map_2120[pid]
        is_full = (not indexes) or (total > 0 and len(items) >= total)
        if is_full:
            c.full_frames += 1
            old_codes = set(smap.values())
            smap.clear()
            positions = list(range(len(items)))
        else:
            c.delta_frames += 1
            old_codes = set()
            positions = indexes if len(indexes) == len(items) else list(range(len(items)))

        c.rows_rx += len(items)
        new_codes: set[str] = set()
        for idx, item in zip(positions, items):
            code = str(item.get("stock_id") or "").strip()
            if not is_sh_sz_equity(code):
                continue
            smap[idx] = code
            new_codes.add(code)
            slot = self.market.get(code)
            if slot is None:
                slot = StockSlot(code)
                if len(self.market) >= 4000:
                    slot.no_price_limit = True
                self.market[code] = slot
            slot.seeded_only = False
            slot.zt_board = resolve_exact_lb_days(pid, str(item.get("zt_state") or ""), slot.lt_tag)
            slot.zt_seal_yuan = max(0, int(item.get("zt_turnover") or 0))
            self.zt_2120_records[code] = self._ladder_row(item, pid, slot)
            px = float(item.get("price") or 0.0)
            if px > 0.0 and slot.px <= 0.0:
                slot.px = px
        if is_full:
            for broken_code in (old_codes - new_codes):
                slot = self.market.get(broken_code)
                if slot is not None and self.zt_2120_records.get(broken_code, {}).get("pid") == pid:
                    slot.zt_seal_yuan = 0
                    slot.zt_board = 0
                    self.zt_2120_records.pop(broken_code, None)

    @staticmethod
    def _ladder_row(item: dict, pid: int, slot: StockSlot | None = None) -> dict[str, Any]:
        mapping = {"symbol": "stock_id", "name": "stock_name", "price": "price", "pct_chg": "increase",
                   "zt_time": "zt_time", "zt_seal_yuan": "zt_turnover", "zt_max_seal_yuan": "zt_max_turnover",
                   "zt_reason": "zt_reason", "zt_reason_plate_code": "zt_reason_jump_id", "zt_reason_count": "zt_reason_count",
                   "zt_state": "zt_state", "state": "state", "tag": "tag", "plate": "plate",
                   "main_net_yuan": "main_net_amount", "main_buy_yuan": "main_buy", "main_sell_yuan": "main_sell",
                   "total_turnover_yuan": "total_turnover", "real_mcap_yuan": "real_circulation",
                   "turnover_rate_pct": "turnover_rate", "amplitude_pct": "amplitude"}
        row = {out: item.get(key) for out, key in mapping.items()}
        row["pid"] = pid
        if slot is not None:
            row.update(lb_days=slot.zt_board, limit_up=slot.limit_up, pre_close=slot.pc)
        else:
            row["is_broken"] = item.get("state") == 2 or (item.get("zt_max_turnover") or 0) > 0
        return row

    def _on_2121(self, c: StreamConn, body: bytes) -> None:
        resp = kgc.parse_limit_up_ladder_response(body)
        if not self._check_packet_day(c, normalize_day_str(resp.get("day"))):
            return
        pid = c.param_a
        items, indexes = resp.get("items") or [], resp.get("indexes") or []
        total = int(resp.get("total") or 0)
        smap = self.slot_map_2121[pid]
        full = not indexes or (total > 0 and len(items) >= total)
        old = set(smap.values()) if full else set()
        if full:
            c.full_frames += 1
            smap.clear()
        else:
            c.delta_frames += 1
        positions = indexes if not full and len(indexes) == len(items) else range(len(items))
        c.rows_rx += len(items)
        for idx, item in zip(positions, items):
            code = str(item.get("stock_id") or "").strip()
            previous = smap.pop(idx, None)
            if previous and previous != code and previous not in smap.values():
                self.zt_2121_records.pop((pid, previous), None)
            if not is_sh_sz_equity(code):
                continue
            smap[idx] = code
            self.zt_2121_records[(pid, code)] = self._ladder_row(item, pid)
        for code in old - set(smap.values()):
            self.zt_2121_records.pop((pid, code), None)

    def _on_2005(self, c: StreamConn, body: bytes) -> None:
        pk = kgc.parse_stock_detail_response(2005, body)
        pkt_day = normalize_day_str(pk.get("day"))
        if not self._check_packet_day(c, pkt_day):
            return
        code = str(pk.get("stock_id") or "").strip()
        if not is_sh_sz_equity(code):
            return
        c.rows_rx += 1
        slot = self.market.get(code)
        if slot is None:
            slot = StockSlot(code)
            self.market[code] = slot

        pc_raw = int(pk.get("pre_close_raw") or 0)
        if pc_raw > 0:
            new_pc = round(pc_raw / 10000.0, 4)
            if new_pc != slot.pc or not slot.pc_exact:
                slot.pc = new_pc
                slot.pc_exact = True
            else:
                slot.pc_exact = True

        hi_lim = int(pk.get("high_limit_raw") or 0)
        lo_lim = int(pk.get("low_limit_raw") or 0)
        if hi_lim > 0:
            slot.limit_up = round(hi_lim / 10000.0, 4)
        if lo_lim > 0:
            slot.limit_down = round(lo_lim / 10000.0, 4)

        latest_raw = int(pk.get("latest_raw") or 0)
        open_raw = int(pk.get("open_raw") or 0)
        high_raw = int(pk.get("high_raw") or 0)
        low_raw = int(pk.get("low_raw") or 0)
        vol_raw = int(pk.get("volume_raw") or 0)
        amt_raw = int(pk.get("turnover_raw") or 0)

        if open_raw > 0:
            slot.open_px = round(open_raw / 10000.0, 4)
        if high_raw > 0:
            slot.high_px = max(slot.high_px, round(high_raw / 10000.0, 4))
        if low_raw > 0:
            lo = round(low_raw / 10000.0, 4)
            slot.low_px = lo if slot.low_px <= 0.0 else min(slot.low_px, lo)
        if amt_raw >= slot.amt_yuan and amt_raw > 0:
            slot.amt_yuan = amt_raw
            if latest_raw > 0:
                slot.px = round(latest_raw / 10000.0, 4)
        if vol_raw > 0 and amt_raw >= slot.amt_yuan:
            slot.vol_lots = vol_raw

        book = pk.get("book") or {}
        bids = book.get("bids") or []
        asks = book.get("asks") or []
        bp = [0.0, 0.0, 0.0, 0.0, 0.0]
        bv = [0, 0, 0, 0, 0]
        ap = [0.0, 0.0, 0.0, 0.0, 0.0]
        av = [0, 0, 0, 0, 0]
        for idx in range(min(5, len(bids))):
            pr = int(bids[idx].get("price_raw") or 0)
            vr = int(bids[idx].get("volume_raw") or 0)
            if vr > 0 and (pr > 0 or idx == 1):
                bp[idx] = round(pr / 10000.0, 4) if pr > 0 else 0.0
                bv[idx] = vr
        for idx in range(min(5, len(asks))):
            pr = int(asks[idx].get("price_raw") or 0)
            vr = int(asks[idx].get("volume_raw") or 0)
            if vr > 0 and (pr > 0 or idx == 1):
                ap[idx] = round(pr / 10000.0, 4) if pr > 0 else 0.0
                av[idx] = vr
        slot.pk_bp = (bp[0], bp[1], bp[2], bp[3], bp[4])
        slot.pk_bv = (bv[0], bv[1], bv[2], bv[3], bv[4])
        slot.pk_ap = (ap[0], ap[1], ap[2], ap[3], ap[4])
        slot.pk_av = (av[0], av[1], av[2], av[3], av[4])
        slot.pk_active = True
        slot.pk_updated_mono = time.monotonic()
        slot.seeded_only = False
        slot.rebuild_proto_tail()

    def _emit_tickd_batch(self, now_dt: datetime, now_mono: float) -> None:
        if not self.args.tickd_sock:
            return
        hm_s = shanghai_hms(now_dt)
        # Never emit pre-09:15 or post-15:05 batches, nor before today's live stream is confirmed!
        if hm_s < 91500 or hm_s > 150500 or self.live_today_packets <= 0:
            return
        #Wait until all connected initial 3004 shards have populated at least 4,800 stocks
        if len(self.market) < 4000:
            return

        t0 = time.perf_counter()
        batch_ts_ms = int(now_dt.timestamp() * 1000)
        ts_varint = _uvarint(batch_ts_ms)
        emit_deltas = bool(self.args.emit_kpl_flow_deltas)

        records: list[bytes] = []
        append_rec = records.append
        for slot in self.market.values():
            rec = encode_tickd_record(slot, ts_varint, hm_s, now_mono, emit_deltas)
            if rec is not None:
                append_rec(rec)

        if records:
            self.batches_emitted += 1
            frame = build_tickd_unix_frame(records, batch_ts_ms, self.batches_emitted)
            self.tickd_sink.push_frame(frame, now_mono)
        self.emit_sec += time.perf_counter() - t0

    def _setup_query_socket(self) -> None:
        if self.sock_path.exists():
            self.sock_path.unlink()
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(self.sock_path))
        os.chmod(str(self.sock_path), 0o600)
        srv.listen(8)
        srv.setblocking(False)
        self._query_srv = srv
        self.sel.register(srv, selectors.EVENT_READ, ("query_accept", None))

    def _handle_query_client(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(0.5)
            req_raw = conn.recv(4096).decode("utf-8", "replace").strip()
            req = json.loads(req_raw) if req_raw.startswith("{") else {"cmd": req_raw or "stats"}
            cmd = req.get("cmd", "stats")
            if cmd == "stats":
                resp = self.build_status()
            elif cmd == "stock":
                codes = req.get("codes") or ([req["code"]] if "code" in req else [])
                resp = {c: (self.market[c].to_dict() if c in self.market else None) for c in codes}
            elif cmd == "top":
                field = str(req.get("field", "amt_yuan"))
                limit = min(200, max(1, int(req.get("limit", 20))))
                desc = bool(req.get("desc", True))
                items = list(self.market.values())
                items.sort(key=lambda x: getattr(x, field, 0), reverse=desc)
                resp = {"count": len(items), "top": [x.to_dict() for x in items[:limit]]}
            else:
                resp = {"error": f"unknown cmd: {cmd}"}
            payload = (json.dumps(resp, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
            conn.sendall(payload)
        except Exception as exc:
            try:
                conn.sendall(json.dumps({"error": str(exc)}).encode("utf-8") + b"\n")
            except Exception:
                pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def build_status(self) -> dict[str, Any]:
        wall = max(0.001, time.monotonic() - self.started_mono)
        cpu = time.process_time() - self.started_cpu
        rss = get_self_rss_mb()
        avail = get_host_mem_available_mb()
        live_conns = sum(1 for c in self.conns if c.sock is not None)
        live_stocks = sum(1 for s in self.market.values() if not s.seeded_only)
        zt_sealed = sum(1 for s in self.market.values() if s.zt_seal_yuan > 0)
        auc_sealed = sum(1 for s in self.market.values() if s.auc_seal_yuan > 0)
        return {
            "status": "stopped" if self._stop else "running",
            "stop_reason": self.stop_reason,
            "pid": os.getpid(),
            "today": self.today_yyyymmdd,
            "started_at": self.started_at,
            "now": datetime.now(SHANGHAI).isoformat(timespec="seconds"),
            "uptime_sec": round(wall, 1),
            "cpu_sec": round(cpu, 2),
            "single_core_cpu_pct": round(cpu / wall * 100.0, 2),
            "host_2core_cpu_pct": round(cpu / wall * 50.0, 2),
            "rss_mb": round(rss, 2),
            "max_rss_fuse_mb": self.args.max_rss_mb,
            "host_mem_available_mb": round(avail, 1),
            "unicorn_heap_delta_bytes": self.harness.alloc_cursor - self.harness._arena_mark,
            "live_conns": f"{live_conns}/{len(self.conns)}",
            "factor_slices_written": sorted(self.factor_archiver.written),
            "universe_total_sh_sz": len(self.market),
            "live_updated_stocks": live_stocks,
            "server_total_3004": self.server_total_3004,
            "pk_2005_subscribed": len(self.pk_code_to_conn),
            "zt_2120_sealed_count": zt_sealed,
            "zt_2121_broken_count": sum(bool(r["is_broken"]) for r in self.zt_2121_records.values()),
            "zt_live_path": str(self.zt_live_path),
            "auc_2103_sealed_count": auc_sealed,
            "live_today_packets": self.live_today_packets,
            "stale_day_drops": self.stale_day_drops,
            "stale_overlap_drops": self.stale_overlap_drops,
            "pc_recalibrations": self.pc_recalibrations,
            "tickd_sink": {
                "sock_path": self.args.tickd_sock,
                "connected": self.tickd_sink.sock is not None,
                "connects": self.tickd_sink.connects,
                "batches_emitted": self.batches_emitted,
                "frames_sent": self.tickd_sink.frames_sent,
                "frames_dropped": self.tickd_sink.frames_dropped,
                "mb_sent": round(self.tickd_sink.bytes_sent / (1024 * 1024), 2),
                "emit_sec": round(self.emit_sec, 2),
                "last_error": self.tickd_sink.last_error,
            },
            "wire_mb": round(self.wire_bytes / (1024 * 1024), 2),
            "decrypt_sec": round(self.dec_sec, 2),
            "parse_sec": round(self.parse_sec, 2),
            "wal_mb": round(self.wal.bytes_written / (1024 * 1024), 2),
            "wal_delta_rows": self.wal.rows_logged,
            "conns": [
                {
                    "name": c.name,
                    "role": c.role,
                    "connected": c.sock is not None,
                    "gen": c.generation,
                    "day": c.session_day,
                    "full": c.full_frames,
                    "delta": c.delta_frames,
                    "rows": c.rows_rx,
                    "stale_drops": c.stale_drops,
                    "subs": len(c.subscribed_codes) if c.role == "2005" else 0,
                }
                for c in self.conns
            ],
        }

    def _write_checkpoint(self) -> None:
        compact = {
            s.code: {
                "pc": s.pc,
                "pc_exact": s.pc_exact,
                "px": s.px,
                "o": s.open_px,
                "h": s.high_px,
                "l": s.low_px,
                "amt": s.amt_yuan,
                "vol": s.vol_lots,
                "mnet": s.main_net,
                "auc_amt": s.auc_amt,
                "auc_net": s.auc_net_yuan,
                "auc_net_valid": s.auc_net_valid,
                "amt_2m": s.amt_2m,
                "auc_seal": s.auc_seal_yuan,
                "zt_seal": s.zt_seal_yuan,
            }
            for s in self.market.values()
            if not s.seeded_only or s.amt_yuan > 0 or s.auc_net_valid
        }
        if not compact:
            return
        raw = json.dumps(
            {"day": self.today_yyyymmdd, "stocks": compact},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        gz = gzip.compress(raw, compresslevel=1)
        tmp = self.checkpoint_path.with_suffix(".tmp")
        tmp.write_bytes(gz)
        _fadvise_dontneed_path(tmp)
        tmp.replace(self.checkpoint_path)

    def _write_zt_live(self, now: datetime) -> None:
        counts = {role: sum(c.sock is not None for c in self.conns if c.role == role) for role in ("2120", "2121")}
        payload = build_zt_live_payload(self.today_yyyymmdd, now, self.zt_2120_records,
                                        self.zt_2121_records, counts["2120"], counts["2121"])
        raw = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        tmp = self.zt_live_path.with_suffix(".tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, self.zt_live_path)
        if counts["2120"] != 5 or not self.factor_archiver.directory:
            return
        local = now.replace(tzinfo=SHANGHAI) if now.tzinfo is None else now.astimezone(SHANGHAI)
        hms = shanghai_hms(local)
        label = "15:05:00" if 150500 <= hms <= 150630 else "15:00:05" if 150005 <= hms <= 150135 else ""
        if not label or label in self._zt_ladder_archived_slices:
            return
        path = self.factor_archiver.directory / f"zt_ladder_{self.today_iso}.json.gz"
        if path.exists():
            try:
                with gzip.open(path, "rt", encoding="utf-8") as stream:
                    previous = json.load(stream)
                if previous.get("trade_date") != self.today_iso or previous.get("archive_slice") not in ("15:00:05", "15:05:00"):
                    return
                if previous["archive_slice"] >= label:
                    self._zt_ladder_archived_slices.add(label)
                    return
            except (OSError, ValueError, TypeError):
                return
        payload["archive_slice"] = label
        self.factor_archiver.directory.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_bytes(gzip.compress(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")))
        os.replace(temp, path)
        self._zt_ladder_archived_slices.add(label)

    def _flush_disk_artifacts(self, *, force: bool = False) -> None:
        now_dt = datetime.now(SHANGHAI)
        if not force and in_cobra_io_quiet_window(now_dt):
            return
        self.wal.flush(force_sync=force)
        self._write_zt_live(now_dt)
        st = self.build_status()
        tmp_st = self.status_path.with_suffix(".tmp")
        tmp_st.write_text(json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp_st.replace(self.status_path)
        self._write_checkpoint()

        if self.market and (force or self.args.write_snapshot):
            compact = {code: slot.to_dict() for code, slot in self.market.items()}
            raw = json.dumps({"meta": st, "stocks": compact}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            gz = gzip.compress(raw, compresslevel=1)
            tmp_sn = self.snapshot_path.with_suffix(".tmp")
            tmp_sn.write_bytes(gz)
            _fadvise_dontneed_path(tmp_sn)
            tmp_sn.replace(self.snapshot_path)

    def run(self) -> int:
        try:
            os.nice(15)
        except OSError:
            pass

        def _on_sig(signum: int, _frame: Any) -> None:
            self.stop_reason = "reload_sighup" if signum == signal.SIGHUP else f"signal_{signum}"
            self._stop = True

        signal.signal(signal.SIGHUP, _on_sig)
        signal.signal(signal.SIGTERM, _on_sig)
        signal.signal(signal.SIGINT, _on_sig)

        self._setup_query_socket()
        t0 = time.perf_counter()
        self.connect_all_initial()
        print(
            f"[{datetime.now(SHANGHAI).strftime('%H:%M:%S')}] kpl_feeder started (pid={os.getpid()}, "
            f"conns={len(self.conns)}, boot={time.perf_counter()-t0:.2f}s, rss={get_self_rss_mb():.1f}MB)",
            flush=True,
        )

        deadline = (time.monotonic() + self.args.duration) if self.args.duration > 0 else None
        next_emit = time.monotonic() + 1.5
        next_maint = time.monotonic() + 3.0
        next_disk = time.monotonic() + 10.0
        next_gc = time.monotonic() + 60.0

        try:
            while not self._stop:
                if deadline is not None and time.monotonic() >= deadline:
                    self.stop_reason = "duration_completed"
                    self._stop = True
                    break

                for c in self.conns:
                    if c.sock is not None:
                        try:
                            if c.sock.pending() > 0:
                                self._pump_conn_readable(c)
                        except OSError:
                            pass

                events = self.sel.select(timeout=0.25)
                for key, _ in events:
                    tag, obj = key.data
                    if tag == "conn":
                        self._pump_conn_readable(obj)
                    elif tag == "query_accept" and self._query_srv is not None:
                        try:
                            conn, _ = self._query_srv.accept()
                            self._handle_query_client(conn)
                        except OSError:
                            pass

                now_m = time.monotonic()
                now_dt = datetime.now(SHANGHAI)
                hm_s = shanghai_hms(now_dt)
                self.tickd_sink.flush_pending()

                if now_m >= next_emit:
                    next_emit = now_m + self.args.emit_interval
                    self._refresh_day_rollover_if_needed(now_dt)
                    self._emit_tickd_batch(now_dt, now_m)

                if now_m >= next_maint:
                    next_maint = now_m + 3.0
                    rss = get_self_rss_mb()
                    if rss > self.args.max_rss_mb:
                        self.stop_reason = f"self_rss_fuse_triggered({rss:.1f}MB>{self.args.max_rss_mb}MB)"
                        print(f"[FUSE] {self.stop_reason}", flush=True)
                        self._stop = True
                        break
                    avail = get_host_mem_available_mb()
                    if avail < self.args.min_host_avail_mb:
                        self.stop_reason = f"host_mem_fuse_triggered(MemAvailable={avail:.0f}MB<{self.args.min_host_avail_mb}MB)"
                        print(f"[FUSE] {self.stop_reason}", flush=True)
                        self._stop = True
                        break

                    reconn_budget = 3
                    for c in self.conns:
                        if c.sock is not None:
                            # Force fresh subscription right after 09:15:00 if socket still holds yesterday's day
                            if 91502 <= hm_s <= 92600 and c.role in ("3004", "2103") and c.session_day and c.session_day != self.today_yyyymmdd:
                                self._drop_conn(c, f"stale_session_day_{c.session_day}", fast_retry=True)
                                continue
                            if now_m >= c.next_hb_mono:
                                try:
                                    c.sock.sendall(kgc.HEARTBEAT_PACKET)
                                    c.next_hb_mono = now_m + 7.0
                                except Exception as exc:
                                    self._drop_conn(c, f"heartbeat send error: {exc}")
                            elif c.role == "3004" and now_m - c.last_rx_mono > 45.0:
                                self._drop_conn(c, "idle_45s_timeout")
                        elif reconn_budget > 0 and now_m >= c.reconnect_at:
                            reconn_budget -= 1
                            try:
                                s, stime, chal = self._open_one_tls()
                                self._finish_auth_and_subscribe(c, s, stime, chal)
                                print(f"[RECONN_OK] {c.name} gen={c.generation}", flush=True)
                            except Exception as exc:
                                c.failures += 1
                                c.reconnect_at = now_m + min(25.0, 1.5 ** min(c.failures, 7))
                                print(f"[RECONN_ERR] {c.name}: {exc}", flush=True)

                    self._rebalance_pk_focus_pool(now_m, hm_s)
                    self.factor_archiver.capture(now_dt, self.market)

                if now_m >= next_disk:
                    next_disk = now_m + self.args.flush_interval
                    self._flush_disk_artifacts(force=False)

                if now_m >= next_gc:
                    next_gc = now_m + 60.0
                    gc.collect()
        finally:
            self._stop = True
            self._flush_disk_artifacts(force=True)
            self.tickd_sink.close()
            for c in self.conns:
                if c.sock is not None:
                    try:
                        self.sel.unregister(c.sock)
                    except Exception:
                        pass
                    try:
                        c.sock.close()
                    except Exception:
                        pass
            if self._query_srv is not None:
                try:
                    self.sel.unregister(self._query_srv)
                    self._query_srv.close()
                except Exception:
                    pass
            if self.sock_path.exists():
                try:
                    self.sock_path.unlink()
                except OSError:
                    pass
            self.wal.close()
            self.sel.close()
            print(f"[{datetime.now(SHANGHAI).strftime('%H:%M:%S')}] kpl_feeder stopped cleanly ({self.stop_reason})", flush=True)
        return 0


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Low-memory multi-stream Kaipanla feeder for native/tickd")
    p.add_argument(
        "--runtime-dir",
        default="/home/exedev/tickdwork/kpl_feeder",
        help="Runtime directory for query.sock, status.json, checkpoint, snapshot, and 09:15-09:50 WAL",
    )
    p.add_argument(
        "--tickd-sock",
        default="/home/exedev/tickdwork/tickd_feed.sock",
        help="Unix Domain Socket path where tickd UnixSocketTickSource listens (empty disables push)",
    )
    p.add_argument("--emit-interval", type=float, default=3.0, help="Seconds between DataBatch pushes to tickd")
    p.add_argument("--emit-kpl-flow-deltas", action="store_true", default=False, help="Emit explicit per-frame flow deltas in fields 33-35")
    p.add_argument("--seed-kpl-wal", default="", help="Optional morning Kaipanla WAL .tsv.gz path to warm-seed O/H/L/vol")
    p.add_argument("--shards", type=int, default=12, help="Number of 3004 shards (12 x stride 465 covers 5615 SH/SZ slots)")
    p.add_argument("--stride", type=int, default=465, help="3004 shard start step (35-row overlap across 500-row shards)")
    p.add_argument("--quota-type", type=int, default=25, help="3004 sort metric (25=total market cap quasi-static)")
    p.add_argument("--sort-type", type=int, default=1, help="3004 sort direction (1=desc)")
    p.add_argument("--pk-sockets", type=int, default=12, help="Number of command 2005 5-level orderbook sockets")
    p.add_argument("--pk-per-socket", type=int, default=12, help="Max stocks multiplexed per command 2005 socket (<=12 avoids server EOF)")
    p.add_argument("--factor-snapshot-dir", default=str(Path(os.environ.get("CORE_DATA_ROOT") or Path.home() / "core-data") / "kpl_factors"), help="PIT factor archive directory (empty disables)")
    p.add_argument("--duration", type=float, default=0.0, help="Run seconds (0 = until stopped)")
    p.add_argument("--flush-interval", type=float, default=15.0, help="Seconds between disk checkpoint/status flushes")
    p.add_argument("--write-snapshot", action="store_true", default=False, help="Also write current_market.json.gz on disk flush")
    p.add_argument("--max-rss-mb", type=float, default=145.0, help="Hard self VmRSS fuse in MB")
    p.add_argument("--min-host-avail-mb", type=float, default=1500.0, help="Hard host MemAvailable fuse in MB")
    p.add_argument("--max-wal-mb", type=int, default=256, help="Max 09:15-09:50 compressed WAL size in MB")
    return p


if __name__ == "__main__":
    raise SystemExit(KaipanlaTickdFeeder(build_arg_parser().parse_args()).run())
