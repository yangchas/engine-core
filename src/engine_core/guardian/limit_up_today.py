"""Schedule adapter for the point-in-time today limit-up pool (C582)."""
from __future__ import annotations

import json
import hashlib
import os
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping
from zoneinfo import ZoneInfo

from ..data_pipeline import limit_up_today as core
from ..data_pipeline.providers.limit_up_today_sources import (
    SourceUnavailable, WencaiThrottled, authorize_wencai_request, fetch_wencai_today,
    read_q2_snapshot, publish_hot_snapshot, read_kpl_zt_live_snapshot,
)
from ..data_pipeline.storage import ArtifactCatalog

SHANGHAI = ZoneInfo("Asia/Shanghai")


@dataclass
class TodayDeps:
    redis_snapshot: Callable[[str], Mapping[str, Any]] = read_q2_snapshot
    wencai_snapshot: Callable[[str], Mapping[str, Any]] = fetch_wencai_today
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(SHANGHAI))
    # Injectable publisher for offline replay and tests.
    publish_hot: Callable[[Mapping[str, Any], list[dict[str, Any]]], Mapping[str, Any]] | None = None
    publish_td: Callable[[Mapping[str, Any], list[dict[str, Any]]], Mapping[str, Any]] | None = None
    state: Any = None  # StateStore holding the wencai daily budget; Redis from the environment when None
    kpl_zt_snapshot: Callable[[str], Mapping[str, Any]] = read_kpl_zt_live_snapshot


class _VerifiedRedis:
    """Verify the existing publisher's writes and restore prior values on failure."""
    def __init__(self, client):
        self.client = client

    def get(self, key):
        return self.client.get(key)

    def pipeline(self, transaction=True):
        return _VerifiedPipeline(self.client)


class _VerifiedPipeline:
    def __init__(self, client):
        self.client, self.plan = client, []

    def set(self, key, value, exat):
        self.plan.append((key, value, exat))
        return self

    def execute(self):
        originals = {key: (self.client.get(key), self.client.ttl(key)) for key, _, _ in self.plan}
        written = []
        try:
            for key, value, deadline in self.plan:
                self.client.set(key, value, exat=deadline)
                written.append((key, value))
            for key, value, _ in self.plan:
                actual = self.client.get(key)
                if isinstance(actual, bytes):
                    actual = actual.decode('utf-8')
                if actual != value or self.client.ttl(key) <= 0:
                    raise RuntimeError('redis_readback_mismatch')
        except Exception:
            for key, value in reversed(written):
                current = self.client.get(key)
                if isinstance(current, bytes):
                    current = current.decode('utf-8')
                if current != value:
                    continue
                previous, ttl = originals[key]
                if previous is None:
                    self.client.delete(key)
                elif ttl > 0:
                    self.client.set(key, previous, ex=ttl)
                else:
                    self.client.set(key, previous)
            raise


def _default_publish_hot(manifest, rows):
    from ..data_pipeline.providers.limit_up_today_sources import SourceUnavailable
    url = os.environ.get('CORE_REDIS_URL') or os.environ.get('REDIS_URL')
    if not url:
        raise SourceUnavailable('core_redis_url_unavailable')
    import redis
    client = redis.Redis.from_url(url, decode_responses=True, socket_timeout=5)
    try:
        return publish_hot_snapshot(manifest, rows, client=_VerifiedRedis(client))
    finally:
        client.close()


def _build_pool(day, sample_time, snapshot, names):
    symbols = snapshot.get('active_symbols', [])
    hashes = snapshot.get('hashes', {})
    suspended, stale = [], []
    for raw in symbols:
        symbol = core.normalize_symbol(raw)
        fields = hashes.get(str(raw)) or hashes.get(symbol) or {}
        if not isinstance(fields, Mapping):
            continue
        stamp = core._source_time(fields.get('ts'))
        if not stamp or stamp[0] > int(sample_time.timestamp() * 1000):
            continue
        quote_day = datetime.fromtimestamp(stamp[0] / 1000, tz=SHANGHAI).date().isoformat()
        if quote_day != day:
            if core._decimal(fields.get('vol')) == 0:
                suspended.append(raw)
            else:
                stale.append({'symbol': symbol, 'trade_date': quote_day})
    suspended_set = set(suspended)
    retained = [symbol for symbol in symbols if symbol not in suspended_set]
    built = core.build_redis_pool(day, sample_time, retained, hashes, st_names=names)
    built['quality']['active_count'] += len(suspended)
    built['quality']['suspended_stale'] = len(suspended)
    built['stale_cross_day'] = stale[:20]
    return built


def _reason(quality):
    return ', '.join(f'{name}={quality.get(name, 0)}' for name in
                     ('missing_hash', 'missing_quote', 'future_quote', 'stale_quote', 'st_unavailable')
                     if quality.get(name, 0)) or 'none'

def _local_datetime(value: Any, fallback: datetime) -> datetime:
    if value in (None, ""):
        parsed = fallback
    else:
        try:
            parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            raise ValueError("sample_time_invalid") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI)
    return parsed.astimezone(SHANGHAI)


def _same_date_universe_names(root: Path, day: str, as_of: datetime) -> Mapping[str, str] | None:
    catalog = ArtifactCatalog(root)
    versions = catalog.read().get("datasets", {}).get("symbol_universe", {}).get("dates", {}).get(day, [])
    available: list[tuple[datetime, Path]] = []
    for item in versions:
        path = Path(str(item.get("manifest") or ""))
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            timestamp = datetime.fromisoformat(str(manifest.get("available_at") or "").replace("Z", "+00:00"))
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=timezone.utc)
            timestamp = timestamp.astimezone(SHANGHAI)
            if timestamp <= as_of:
                available.append((timestamp, path))
        except (OSError, ValueError, TypeError):
            continue
    if not available:
        return None
    try:
        rows = catalog.read_rows(max(available, key=lambda item: item[0])[1])
    except (OSError, ValueError, TypeError):
        return None
    names: dict[str, str] = {}
    for row in rows:
        symbol = core.normalize_symbol(row.get("symbol", row.get("code")))
        name = row.get("name", row.get("short_name", row.get("security_name")))
        if symbol and name not in (None, ""):
            names[symbol] = str(name)
    return names


def _manifest(day: str, sample_time: datetime, rows: list[dict[str, Any]], *, provider: str,
              provider_chain: list[str], status: str, attempts: list[dict[str, Any]],
              quality: Mapping[str, Any], details: Mapping[str, Any]) -> dict[str, Any]:
    pct_values = [row.get("pct") for row in rows if row.get("pct") is not None]
    return {
        "schema_version": core.SCHEMA_VERSION,
        "dataset": core.DATASET,
        "trade_date": day,
        "source": provider,
        "provider": provider,
        "provider_chain": provider_chain,
        "provider_attempts": attempts,
        "available_at": sample_time.isoformat(timespec="seconds"),
        "fetched_at": sample_time.isoformat(timespec="seconds"),
        "as_of": sample_time.isoformat(timespec="seconds"),
        "captured_at": sample_time.isoformat(timespec="seconds"),
        "business_status": status,
        "degraded": status == "DEGRADED" or provider != "kpl_2120_live",
        "quality": {"coverage": quality.get("coverage"), "expected_basis": quality.get("expected_basis"),
                    "expected_count": quality.get("expected_count"), "missing": quality.get("missing"),
                    "field_completeness": quality.get("field_completeness", {}),
                    "partial": bool(quality.get("partial")), **dict(quality)},
        "field_units": {"symbol": "none", "date": "iso_date", "as_of": "iso_datetime",
                        "pct": "percent", "limit_price": "yuan", "seal_amount": "yuan",
                        "ask1_amount": "yuan", "open_count": "count", "first_limit_time": "local_time",
                        "final_limit_time": "local_time", "source_ts": "iso_datetime"},
        "source_dates": {provider: day},
        "source_asof": sample_time.isoformat(timespec="seconds"),
        "inputs": {"sample_as_of": sample_time.isoformat(timespec="seconds"),
                   "source_chain": provider_chain},
        "sample_scope": None,
        "point_in_time": True,
        "quality_details": dict(details),
        "pct_range": ([min(pct_values), max(pct_values)] if pct_values else None),
    }


def _commit(root: Path, day: str, rows: list[dict[str, Any]], manifest: dict[str, Any],
            *, provider: str, clock: Callable[[], datetime]) -> dict[str, Any]:
    # Preserve the catalog's content identity without writing an artifact.
    from ..data_pipeline.storage import canonical_json
    payload = b"\n".join(canonical_json(dict(row)) for row in rows) + (b"\n" if rows else b"")
    digest = hashlib.sha256(payload).hexdigest()
    identity = {"payload_sha256": digest, "inputs": dict(manifest["inputs"])}
    version = "sha256-" + hashlib.sha256(canonical_json(identity)).hexdigest()[:16]
    return {**manifest, "version": version, "sha256": digest, "row_count": len(rows),
            "storage_backend": "redis"}


def _publish_hot(deps: TodayDeps, manifest: Mapping[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    try:
        result = (deps.publish_hot or _default_publish_hot)(manifest, rows)
        return dict(result) if isinstance(result, Mapping) else {"status": "unknown"}
    except Exception as exc:  # noqa: BLE001 - report publication failure to the caller
        return {"status": "failed", "error": type(exc).__name__}


def _publish_td(deps: TodayDeps, manifest: Mapping[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    if deps.publish_td is None:
        return {"status": "not_configured", "target": "core_data.limit_up_pool_today_v1"}
    try:
        result = deps.publish_td(manifest, rows)
        return dict(result) if isinstance(result, Mapping) else {"status": "unknown"}
    except Exception as exc:  # noqa: BLE001 - no TD schema creation is allowed in this card
        return {"status": "failed", "error": type(exc).__name__}


def _kpl_sample(day: str, root: Path, deps: TodayDeps, sample_time: datetime,
                built: Mapping[str, Any], *, wencai_error: str | None = None) -> tuple[int, dict[str, Any]]:
    rows = built['rows']
    status = 'FORMAL' if built['kpl_terminal'] else 'PROVISIONAL'
    attempts = [{'provider': 'kpl_2120_live', 'result': 'ACCEPTED', 'elapsed_ms': 0,
                 'reason': 'kpl_snapshot', 'row_count': len(rows)}]
    if wencai_error:
        attempts.append({'provider': 'wencai', 'result': 'ERROR', 'elapsed_ms': 0,
                         'reason': wencai_error, 'row_count': 0})
    quality = {'coverage': None, 'expected_basis': 'not_applicable', 'expected_count': len(rows),
               'missing': 0, 'field_completeness': {}, 'partial': False}
    details = {'ladder_sentiment': built['ladder_sentiment'], 'broken_count': len(built['broken_rows']),
               'failed_promote_count': len(built['failed_promote_rows']),
               'broken_rows': built['broken_rows'][:20], 'kpl_terminal': built['kpl_terminal'],
               'wencai_error': wencai_error}
    manifest = _manifest(day, sample_time, rows, provider='kpl_2120_live',
                         provider_chain=['kpl_2120_live', 'redis_q2', 'wencai'], status=status,
                         attempts=attempts, quality=quality, details=details)
    committed = _commit(root, day, rows, manifest, provider='kpl_2120_live', clock=deps.clock)
    hot = _publish_hot(deps, committed, rows)
    if hot.get('status') == 'failed':
        return 75, {'contract': 1, 'status': 'failed', 'error_code': 'HOT_PUBLISH_FAILED',
                    'retryable': True, 'artifacts': [], 'detail': hot}
    cold = _publish_td(deps, committed, rows) if wencai_error else {'status': 'not_applicable'}
    return 0, {'contract': 1, 'status': 'ok', 'error_code': '', 'retryable': False, 'artifacts': [],
               'detail': {'version': committed['version'], 'as_of': committed['as_of'],
                          'row_count': len(rows), 'business_status': status, 'hot_publish': hot,
                          'td_publish': cold}}


def _redis_sample(day: str, root: Path, deps: TodayDeps, *, as_of: Any = None,
                  fallback_policy: str = "none", prior_attempts: list[dict[str, Any]] | None = None) -> tuple[int, dict[str, Any]]:
    try:
        snapshot = deps.redis_snapshot(day)
    except SourceUnavailable as exc:
        return 75, {"contract": 1, "status": "failed", "error_code": "Q2_UNAVAILABLE",
                    "retryable": True, "artifacts": [],
                    "detail": {"error": str(exc), "configured_fallback": fallback_policy}}
    except Exception as exc:  # noqa: BLE001
        return 75, {"contract": 1, "status": "failed", "error_code": "Q2_READ_FAILED",
                    "retryable": True, "artifacts": [], "detail": type(exc).__name__}
    observed_at = _local_datetime(None, deps.clock())
    requested_time = _local_datetime(as_of, observed_at)
    elapsed = (observed_at - requested_time).total_seconds()
    sample_time = (observed_at if as_of not in (None, "") and
                   observed_at.date() == requested_time.date() and 0 < elapsed <= 240
                   else requested_time)
    names = _same_date_universe_names(root, day, sample_time)
    try:
        built = _build_pool(day, sample_time, snapshot, names)
    except (TypeError, ValueError) as exc:
        return 40, {"contract": 1, "status": "failed", "error_code": "Q2_SNAPSHOT_INVALID",
                    "retryable": False, "artifacts": [], "detail": type(exc).__name__}
    quality = dict(built["quality"])
    active = int(quality["active_count"])
    missing = int(quality["missing_hash"] + quality["missing_quote"] + quality["future_quote"] +
                  quality["stale_quote"])
    coverage = (int(quality["valid_quote"]) / active) if active else None
    complete_zero = not built["rows"] and missing == 0 and active > 0
    if not built["rows"] and not complete_zero:
        return 40, {"contract": 1, "status": "failed", "error_code": "Q2_POOL_EMPTY_INCOMPLETE",
                    "retryable": False, "artifacts": [], "detail": {**quality, "reason": _reason(quality),
                               "stale_cross_day": built["stale_cross_day"]}}
    st_unavailable = int(quality["st_unavailable"]) > 0
    status = "FORMAL" if built["redis_terminal"] and names is not None and not st_unavailable else (
        "DEGRADED" if st_unavailable or missing else "PROVISIONAL")
    attempts = (prior_attempts or []) + [{"provider": "redis_q2", "result": "ACCEPTED", "elapsed_ms": 0, "reason": "q2_active_hashes",
                 "row_count": len(built["rows"])}]
    manifest_quality = {"coverage": coverage, "expected_basis": "not_applicable",
                        "expected_count": active, "missing": missing,
                        "field_completeness": {"px": "PARTIAL" if missing else "COMPLETE",
                                               "pc": "PARTIAL" if missing else "COMPLETE",
                                               "seal_amount": "MISSING"},
                        "partial": bool(missing or st_unavailable)}
    manifest = _manifest(day, sample_time, built["rows"], provider="redis_q2", provider_chain=["kpl_2120_live", "redis_q2", "wencai"],
                         status=status, attempts=attempts, quality=manifest_quality,
                         details={"redis_terminal": built["redis_terminal"], "st_filter": "UNAVAILABLE" if st_unavailable else
                                  "AVAILABLE" if names is not None else "UNAVAILABLE",
                                  "seal_amount": "UNAVAILABLE_REDIS_FIELD", "limit_pool": quality})
    committed = _commit(root, day, built["rows"], manifest, provider="redis_q2", clock=deps.clock)
    hot = _publish_hot(deps, committed, built["rows"])
    if hot.get("status") == "failed":
        return 75, {"contract": 1, "status": "failed", "error_code": "HOT_PUBLISH_FAILED", "retryable": True, "artifacts": [], "detail": hot}
    return (10 if status == "DEGRADED" else 0), {"contract": 1,
            "status": "degraded" if status == "DEGRADED" else "ok", "error_code": "",
            "retryable": False, "artifacts": [],
            "detail": {"version": committed["version"], "as_of": committed["as_of"],
                       "row_count": len(built["rows"]), "business_status": status,
                       "redis_terminal": built["redis_terminal"], "fallback": fallback_policy,
                       "hot_publish": hot, "reason": _reason(quality),
                       "stale_cross_day": built["stale_cross_day"]}}


def _close_confirmation(day: str, root: Path, deps: TodayDeps, args: Mapping[str, Any], *,
                        as_of: Any = None, intraday_fallback: bool = False,
                        prior_attempts: list[dict[str, Any]] | None = None) -> tuple[int, dict[str, Any]]:
    redis_snapshot = None
    redis_built = None
    redis_error = None
    kpl_built = None
    kpl_error = None
    if intraday_fallback:
        redis_error = "SourceUnavailable"
    else:
        try:
            cutoff = _local_datetime(as_of, deps.clock())
            kpl_built = core.build_kpl_live_pool(day, cutoff, deps.kpl_zt_snapshot(day))
        except (SourceUnavailable, ValueError) as exc:
            kpl_error = str(exc)[:160]
        if kpl_built is None:
            try:
                redis_snapshot = deps.redis_snapshot(day)
            except Exception as exc:  # noqa: BLE001 - WenCai remains the configured close fallback
                redis_error = type(exc).__name__
    request_clock = deps.clock()
    request_time = _local_datetime(None, request_clock)
    if not intraday_fallback and not "15:20:00" <= request_time.strftime("%H:%M:%S") <= "16:00:00":
        return 40, {"contract": 1, "status": "failed", "error_code": "WENCAI_WINDOW_CLOSED",
                    "retryable": False, "artifacts": [],
                    "detail": {"allowed_window": "15:20:00-16:00:00",
                               "request_time": request_time.isoformat(timespec="seconds")}}
    pre_request_time = _local_datetime(as_of, request_clock)
    min_interval = args.get("wencai_min_interval_seconds", 1800)
    max_per_day = args.get("wencai_max_requests_per_day", 1)
    try:
        if not intraday_fallback and args.get("wencai_confirmation") is not True:
            raise ValueError("wencai_confirmation_not_configured")
        from ..runtime_state import StateStore
        throttle = authorize_wencai_request(deps.state if deps.state is not None else StateStore(), day, pre_request_time,
                                            min_interval_seconds=min_interval,
                                            max_requests_per_day=max_per_day)
        fetched = deps.wencai_snapshot(day)
    except Exception as exc:  # noqa: BLE001
        if kpl_built is not None and kpl_built['kpl_terminal']:
            return _kpl_sample(day, root, deps, pre_request_time, kpl_built, wencai_error=type(exc).__name__)
        if redis_snapshot is not None:
            names = _same_date_universe_names(root, day, pre_request_time)
            try:
                failed_query_redis = _build_pool(day, pre_request_time, redis_snapshot, names)
            except (TypeError, ValueError):
                failed_query_redis = None
            if failed_query_redis and failed_query_redis["redis_terminal"]:
                quality = dict(failed_query_redis["quality"])
                st_unavailable = int(quality["st_unavailable"]) > 0 or names is None
                status = "DEGRADED" if st_unavailable else "FORMAL"
                attempts = [{"provider": "redis_q2", "result": "ACCEPTED", "elapsed_ms": 0,
                             "reason": "terminal_snapshot_after_wencai_unavailable",
                             "row_count": len(failed_query_redis["rows"])},
                            {"provider": "wencai", "result": "ERROR", "elapsed_ms": 0,
                             "reason": type(exc).__name__, "row_count": 0}]
                missing = int(quality["missing_hash"] + quality["missing_quote"] +
                              quality["future_quote"] + quality["stale_quote"])
                coverage = (int(quality["valid_quote"]) / int(quality["active_count"])) if quality["active_count"] else None
                manifest = _manifest(
                    day, pre_request_time, failed_query_redis["rows"], provider="redis_q2",
                    provider_chain=["redis_q2", "wencai"], status=status, attempts=attempts,
                    quality={"coverage": coverage, "expected_basis": "not_applicable",
                             "expected_count": int(quality["active_count"]), "missing": missing,
                             "field_completeness": {"seal_amount": "MISSING"},
                             "partial": status != "FORMAL"},
                    details={"redis_terminal": True, "st_filter": "UNAVAILABLE" if st_unavailable else "AVAILABLE",
                             "wencai_error": type(exc).__name__, "seal_amount": "UNAVAILABLE_REDIS_FIELD",
                             "limit_pool": quality})
                committed = _commit(root, day, failed_query_redis["rows"], manifest,
                                    provider="redis_q2", clock=deps.clock)
                hot = _publish_hot(deps, committed, failed_query_redis["rows"])
                if hot.get("status") == "failed":
                    return 75, {"contract": 1, "status": "failed", "error_code": "HOT_PUBLISH_FAILED", "retryable": True, "artifacts": [], "detail": hot}
                cold = _publish_td(deps, committed, failed_query_redis["rows"])
                return (0 if status == "FORMAL" else 10), {"contract": 1,
                        "status": "ok" if status == "FORMAL" else "degraded", "error_code": "",
                        "retryable": False, "artifacts": [],
                        "detail": {"version": committed["version"], "as_of": committed["as_of"],
                                   "row_count": len(failed_query_redis["rows"]), "business_status": status,
                                   "redis_terminal": True, "wencai_error": type(exc).__name__,
                                   "hot_publish": hot, "td_publish": cold, "reason": _reason(quality),
                                   "stale_cross_day": failed_query_redis["stale_cross_day"]}}
        code = "WENCAI_THROTTLED" if isinstance(exc, WencaiThrottled) else "WENCAI_UNAVAILABLE"
        return (40 if code == "WENCAI_THROTTLED" else 75), {"contract": 1, "status": "failed",
                "error_code": code, "retryable": code != "WENCAI_THROTTLED", "artifacts": [],
                "detail": {"error": str(exc)[:160], "redis_error": redis_error}}
    completion_time = _local_datetime(None, deps.clock())
    sample_time = max(_local_datetime(as_of, request_clock), completion_time)
    wencai = core.parse_wencai_pool(fetched.get("records", []), day)
    if kpl_built is not None:
        names = {}
        redis_rows = kpl_built['rows']
    elif redis_snapshot is not None:
        names = _same_date_universe_names(root, day, sample_time)
        try:
            redis_built = _build_pool(day, sample_time, redis_snapshot, names)
            redis_rows = redis_built["rows"]
        except (TypeError, ValueError) as exc:
            redis_error = type(exc).__name__
            redis_built = None
            redis_rows = None
    else:
        names = None
        redis_rows = None
    merged = core.merge_confirmations(redis_rows, wencai["rows"], day, sample_time)
    if not merged["rows"] and int(fetched.get("reported_total") or 0) != 0:
        return 40, {"contract": 1, "status": "failed", "error_code": "WENCAI_POOL_EMPTY_UNVERIFIED",
                    "retryable": False, "artifacts": [], "detail": {"reported_total": fetched.get("reported_total")}}
    st_unavailable = bool(redis_built and int(redis_built["quality"]["st_unavailable"]) > 0)
    wencai_complete = bool(fetched.get("complete", False) and not fetched.get("truncated", False) and
                           wencai["date_suffix_verified"] and
                           int(fetched.get("reported_total") or 0) == len(wencai["rows"]))
    redis_terminal = bool((kpl_built and kpl_built['kpl_terminal']) or
                          (redis_built and redis_built["redis_terminal"] and names is not None and not st_unavailable))
    if redis_built is None and kpl_built is None:
        formal = wencai_complete
    elif redis_terminal:
        formal = not wencai_complete or merged["confirmed"]
    else:
        formal = wencai_complete and merged["confirmed"]
    if intraday_fallback:
        formal = False
    published_rows = (redis_rows if redis_terminal and not wencai_complete else merged["rows"])
    status = "DEGRADED" if intraday_fallback else ("FORMAL" if formal else ("PROVISIONAL" if (redis_built is None and kpl_built is None) else "DEGRADED"))
    provider = "kpl_2120_live" if kpl_built is not None else "redis_q2" if redis_built is not None else "wencai"
    chain = ["kpl_2120_live", "redis_q2", "wencai"]
    attempts = prior_attempts or [{"provider": "kpl_2120_live", "result": "ACCEPTED" if kpl_built else "ERROR",
                 "elapsed_ms": 0, "reason": "close_snapshot" if kpl_built else kpl_error or "unavailable",
                 "row_count": len(kpl_built['rows']) if kpl_built else 0}]
    if redis_built is not None:
        attempts.append({"provider": "redis_q2", "result": "ACCEPTED", "elapsed_ms": 0,
                         "reason": "close_terminal_snapshot", "row_count": len(redis_rows or [])})
    elif kpl_built is None:
        attempts.append({"provider": "redis_q2", "result": "ERROR", "elapsed_ms": 0,
                         "reason": redis_error or "unavailable", "row_count": 0})
    attempts.append({"provider": "wencai", "result": "ACCEPTED", "elapsed_ms": 0,
                     "reason": "single_low_frequency_confirmation", "row_count": len(wencai["rows"])})
    row_count = len(published_rows)
    quality = {"coverage": 1.0 if merged["confirmed"] or (redis_built is None and wencai_complete) else None,
               "expected_basis": "not_applicable",
               "expected_count": len(redis_rows) if redis_rows is not None else len(wencai["rows"]),
               "missing": len(merged["redis_only"]) + len(merged["wencai_only"]),
               "field_completeness": {"seal_amount": "PARTIAL" if any(row.get("seal_amount") is not None for row in published_rows) else "MISSING"},
               "partial": not formal}
    manifest = _manifest(day, sample_time, published_rows, provider=provider, provider_chain=chain,
                         status=status, attempts=attempts, quality=quality,
                         details={"redis_terminal": bool(redis_built and redis_built["redis_terminal"]),
                                  "ladder_sentiment": kpl_built['ladder_sentiment'] if kpl_built else {},
                                  "limit_pool": redis_built["quality"] if redis_built else {},
                                  "st_filter": "UNAVAILABLE" if names is None or st_unavailable else "AVAILABLE",
                                  "wencai_date_suffixes": wencai["date_suffixes"],
                                  "wencai_date_suffix_verified": wencai["date_suffix_verified"],
                                  "cross_check": {"redis_only": merged["redis_only"],
                                                  "wencai_only": merged["wencai_only"],
                                                  "confirmed": merged["confirmed"]},
                                  "wencai_complete": wencai_complete,
                                  "wencai_reported_total": fetched.get("reported_total"),
                                  "wencai_row_count": len(wencai["rows"]),
                                  "throttle": throttle, "redis_error": redis_error})
    committed = _commit(root, day, published_rows, manifest, provider=provider, clock=deps.clock)
    hot = _publish_hot(deps, committed, published_rows)
    if hot.get("status") == "failed":
        return 75, {"contract": 1, "status": "failed", "error_code": "HOT_PUBLISH_FAILED", "retryable": True, "artifacts": [], "detail": hot}
    cold = ({"status": "not_applicable"} if intraday_fallback else
            _publish_td(deps, committed, published_rows))
    return (0 if formal else 10), {"contract": 1, "status": "ok" if formal else "degraded",
            "error_code": "", "retryable": False, "artifacts": [],
            "detail": {"version": committed["version"], "as_of": committed["as_of"],
                       "row_count": row_count, "business_status": status,
                       "redis_only": merged["redis_only"], "wencai_only": merged["wencai_only"],
                       "request_count": fetched.get("request_count", 1), "truncated": fetched.get("truncated", False),
                       "hot_publish": hot, "td_publish": cold,
                       "reason": _reason(redis_built["quality"]) if redis_built else "redis_unavailable",
                       "stale_cross_day": redis_built["stale_cross_day"] if redis_built else []}}


def run(request: Mapping[str, Any], root: str | Path, *, dry_run: bool = False,
        deps: TodayDeps | None = None) -> tuple[int, dict[str, Any]]:
    """Run one schedule-configured sample with bounded WenCai fallback."""
    if dry_run:
        return 0, {"contract": 1, "status": "not_applicable", "error_code": "",
                   "retryable": False, "artifacts": [], "detail": "dry_run"}
    args = request.get("args") if isinstance(request.get("args"), Mapping) else {}
    tier = str(args.get("tier") or "redis")
    raw_day = request.get("data_date") or request.get("trade_date") or request.get("target_day")
    try:
        day = date.fromisoformat(str(raw_day)).isoformat()
    except (TypeError, ValueError):
        return 64, {"contract": 1, "status": "failed", "error_code": "CONFIG_ERROR",
                    "retryable": False, "artifacts": [], "detail": "trade_date_required"}
    root_path = Path(root).expanduser()
    deps = deps or TodayDeps()
    if tier == "redis":
        fallback = str(args.get("failure_fallback") or "none")
        if request.get("degrade_requested") is True and fallback == "none":
            fallback = "wencai"
        observed = _local_datetime(None, deps.clock())
        requested = _local_datetime(request.get('as_of'), observed)
        elapsed = (observed - requested).total_seconds()
        sample = observed if request.get('as_of') not in (None, '') and observed.date() == requested.date() and 0 < elapsed <= 240 else requested
        if sample.strftime('%H:%M:%S') < '09:30:00':
            attempt = {'provider': 'kpl_2120_live', 'result': 'SKIPPED', 'elapsed_ms': 0,
                       'reason': 'preopen_auction_uses_redis_q2', 'row_count': 0}
        else:
            try:
                built = core.build_kpl_live_pool(day, sample, deps.kpl_zt_snapshot(day))
                return _kpl_sample(day, root_path, deps, sample, built)
            except (SourceUnavailable, ValueError) as exc:
                attempt = {'provider': 'kpl_2120_live', 'result': 'ERROR', 'elapsed_ms': 0,
                           'reason': str(exc)[:160], 'row_count': 0}
        result = _redis_sample(day, root_path, deps, as_of=request.get("as_of"),
                               fallback_policy=fallback, prior_attempts=[attempt])
        if fallback == "wencai" and result[1].get("error_code") in ("Q2_UNAVAILABLE", "Q2_READ_FAILED", "Q2_SNAPSHOT_INVALID", "Q2_POOL_EMPTY_INCOMPLETE"):
            return _close_confirmation(day, root_path, deps, args, as_of=request.get("as_of"),
                                       intraday_fallback=True, prior_attempts=[attempt])
        return result
    if tier == "close_confirm":
        return _close_confirmation(day, root_path, deps, args, as_of=request.get("as_of"))
    return 64, {"contract": 1, "status": "failed", "error_code": "CONFIG_ERROR",
                "retryable": False, "artifacts": [], "detail": "tier_invalid"}
