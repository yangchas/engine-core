"""C582 tests replay only captured upstream responses and real catalog artifacts."""
from __future__ import annotations

import gzip
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from engine_core.data_pipeline import limit_up_today as core
from engine_core.data_pipeline import cold_archive, dataset_contract
from engine_core.data_pipeline.dataset_contract import load_spec
from engine_core.data_pipeline.providers.limit_up_today_sources import publish_hot_snapshot
from engine_core.data_pipeline.storage import canonical_json
from tests.test_c1145_cold_archive import Redis
from engine_core.data_pipeline.providers.limit_up_today_sources import SourceUnavailable
from engine_core.data_pipeline.registry import get_dataset
from engine_core.guardian import limit_up_today as runner


ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / "tests" / "fixtures" / "real"
DAY = "2026-10-28"
SHANGHAI = ZoneInfo("Asia/Shanghai")


def test_real_kpl_snapshot_runner_and_contract(tmp_path):
    from tests.memory_redis import MemoryRedis
    from engine_core.data_pipeline.providers.limit_up_today_sources import read_kpl_zt_live_snapshot
    path = Path(__file__).parent / 'fixtures/real/kpl_zt_live_2026-12-10_close.json'
    raw = json.loads(path.read_text())
    day = raw['trade_date']
    redis = MemoryRedis()
    redis.set(f'core:kpl:zt_live:{day}', path.read_text(), ex=604800)
    snapshot = read_kpl_zt_live_snapshot(day, client=redis)
    stamp = snapshot['updated_at']
    published = []
    deps = runner.TodayDeps(kpl_zt_snapshot=lambda _: snapshot, clock=lambda: datetime.fromisoformat(stamp),
                            publish_hot=lambda manifest, rows: published.append((manifest, rows)) or {'status': 'offline_replay'})
    code, response = runner.run({'data_date': day, 'as_of': stamp, 'args': {'tier': 'redis'}}, tmp_path, deps=deps)
    assert code == 0, response
    manifest, rows = published[0]
    assert manifest['provider'] == 'kpl_2120_live'
    assert manifest['quality_details']['ladder_sentiment'] == snapshot['ladder_sentiment']
    raw_by_symbol = {r['symbol'].split('.')[0]: r for r in snapshot['sealed_rows']}
    row = next(r for r in rows if r['first_limit_time'] and r['max_seal_amount'] and r['lb_days'] and r['zt_reason'])
    source = raw_by_symbol[row['symbol']]
    assert row['first_limit_time'] == datetime.fromtimestamp(float(source['zt_time']), SHANGHAI).strftime('%H:%M:%S')
    assert row['max_seal_amount'] == float(source['zt_max_seal_yuan'])
    assert row['seal_retention_ratio'] == round(float(source['zt_seal_yuan']) / float(source['zt_max_seal_yuan']), 4)
    assert row['lb_days'] == int(source['lb_days']) and row['zt_reason'] == source['zt_reason']
    spec = load_spec('limit_up_pool_today')
    report = dataset_contract.Report('limit_up_pool_today', day, tmp_path)
    payload = b'\n'.join(canonical_json(row) for row in rows) + b'\n'
    dataset_contract._check_manifest(report, 'limit_up_pool_today', day, manifest, manifest, rows, payload, spec)
    dataset_contract._check_rows(report, day, manifest, rows, spec)
    dataset_contract._check_coverage(report, None, day, manifest, rows, spec)
    dataset_contract._check_idempotency(report, manifest, rows, payload, spec)
    assert report.passed, report.summary()


def test_real_kpl_terminal_survives_wencai_failure(tmp_path):
    from engine_core.runtime_state import StateStore
    from tests.memory_redis import MemoryRedis
    path = Path(__file__).parent / 'fixtures/real/kpl_zt_live_2026-12-10_close.json'
    snapshot = json.loads(path.read_text())
    stamp = datetime.fromisoformat(snapshot['updated_at'])
    def unavailable(_):
        raise SourceUnavailable('offline')
    published = []
    deps = runner.TodayDeps(kpl_zt_snapshot=lambda _: snapshot, redis_snapshot=unavailable,
                            wencai_snapshot=unavailable, clock=lambda: stamp,
                            state=StateStore(MemoryRedis()),
                            publish_hot=lambda manifest, rows: published.append((manifest, rows)) or {'status': 'offline_replay'})
    code, response = runner.run({'data_date': snapshot['trade_date'], 'as_of': stamp.isoformat(),
                                 'args': {'tier': 'close_confirm', 'wencai_confirmation': True}}, tmp_path, deps=deps)
    assert code == 0, response
    assert published[0][0]['provider'] == 'kpl_2120_live'
    assert published[0][0]['business_status'] == 'FORMAL'
    assert published[0][0]['provider_attempts'][-1]['provider'] == 'wencai'


def _raw(name: str):
    return json.loads((REAL / name).read_text(encoding="utf-8"))


def _rows(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def _actual_names() -> dict[str, str]:
    path = REAL / "core_artifacts/c594/symbol_universe/2026-10-28/C582-actual/rows.jsonl.gz"
    return {row["symbol"]: row["name"] for row in _rows(path) if row.get("symbol") and row.get("name")}


def _replay_catalog(root: Path) -> None:
    """Point a temporary catalog at the captured same-day reference artifact."""
    manifest_path = (REAL / "core_artifacts/c594/symbol_universe/2026-10-28/C582-actual/manifest.json").resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    catalog = {"schema_version": 1, "datasets": {"symbol_universe": {
        "dates": {DAY: [{"manifest": str(manifest_path), "version": manifest["version"],
                          "available_at": manifest["available_at"]}]},
        "latest": {"trade_date": DAY, "version": manifest["version"]}}}}
    (root / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")


def _wencai_response() -> dict:
    records = _raw("wencai_limit_up_pool_today_2026-10-28_0702.json")
    return {"records": records, "reported_total": len(records), "request_count": 1,
            "complete": True, "truncated": False}


def test_registry_and_contract_spec_register_pit_dataset():
    assert runner.TodayDeps().publish_hot is None
    spec = get_dataset("limit_up_pool_today")
    contract = load_spec("limit_up_pool_today")
    assert spec.key_fields == ("symbol", "date", "as_of")
    assert spec.source_preference == ("kpl_2120_live", "redis_q2", "wencai")
    assert spec.redis_ttl_trade_days == 5 and spec.redis_ttl_seconds is None
    assert contract["primary_key"] == ["symbol", "date", "as_of"]
    assert contract["columns"]["seal_amount"]["all_null_ok"] is True


def test_board_bands_and_real_q2_pit_filtering():
    assert core.normalize_symbol("000001.SZ") == "000001"
    assert [core.board_limit_percent(code) for code in
            ("688001", "689001", "300750", "830001", "430001", "920001", "600519")] == [20, 20, 20, 30, 30, 30, 10]
    snapshot = _raw("q2_limit_up_pool_today_2026-10-28_0702.json")
    built = core.build_redis_pool(
        DAY, datetime.fromisoformat("2026-10-28T15:00:01+08:00"),
        snapshot["active_symbols"], snapshot["hashes"], st_names=_actual_names())
    assert built["rows"]
    assert built["quality"]["future_quote"] > 0
    assert built["quality"]["stale_quote"] > 0
    cutoff = datetime.fromisoformat(built["as_of"])
    for row in built["rows"]:
        assert datetime.fromisoformat(row["source_ts"]) <= cutoff
        assert row["seal_amount"] is None
        assert row["st_status"] == "NON_ST"
    unavailable = core.build_redis_pool(
        DAY, datetime.fromisoformat("2026-10-28T15:00:10+08:00"),
        snapshot["active_symbols"], snapshot["hashes"], st_names=None)
    assert unavailable["rows"] and all(row["st_status"] == "UNAVAILABLE" for row in unavailable["rows"])


def test_wencai_real_dated_fields_and_three_source_close_crosscheck():
    q2 = _raw("q2_limit_up_pool_today_2026-10-28_0702.json")
    wencai_records = _raw("wencai_limit_up_pool_today_2026-10-28_0702.json")
    wencai = core.parse_wencai_pool(wencai_records, DAY)
    assert wencai["date_suffix_verified"] is True
    assert wencai["date_suffixes"] == ["20261028"]
    seal_row = next(row for row in wencai["rows"] if row["symbol"] == "000554")
    assert seal_row["seal_amount"] == pytest.approx(2_563_158.0)
    source_row = next(row for row in wencai_records if core._record_symbol(row) == "000554")
    assert float(source_row["涨停封单量[20261028]"]) * float(source_row["最新价"]) == pytest.approx(seal_row["seal_amount"])

    names = _actual_names()
    redis = core.build_redis_pool(
        DAY, datetime.fromisoformat("2026-10-28T15:00:10+08:00"),
        q2["active_symbols"], q2["hashes"], st_names=names)
    daily_path = REAL / "core_artifacts/c594/daily_kline/2026-10-28/C582-formal/rows.jsonl.gz"
    daily = core.derive_daily_kline_limit_up(_rows(daily_path), DAY, st_names=names)
    redis_set, daily_set = {row["symbol"] for row in redis["rows"]}, set(daily["symbols"])
    wencai_set = {row["symbol"] for row in wencai["rows"]}
    assert len(redis_set) == len(daily_set) == 71
    assert redis_set == daily_set
    assert sorted(redis_set - wencai_set) == ["605488"]
    assert sorted(wencai_set - redis_set) == ["920220", "920896"]
    assert "920220" not in {row["symbol"] for row in _rows(daily_path)}
    assert "920896" not in {row["symbol"] for row in _rows(daily_path)}


def test_runner_keeps_distinct_pit_versions_and_checks_contract(tmp_path, monkeypatch):
    _replay_catalog(tmp_path)
    snapshot = _raw("q2_limit_up_pool_today_2026-10-28_0702.json")
    clock = lambda: datetime.fromisoformat("2026-10-28T15:05:00+08:00")
    class MemoryStore:
        def __init__(self):
            self.rows = {}

        def read(self, dataset, day, version):
            return list(self.rows.get((dataset, day, version), {}).values())

        def write(self, dataset, day, version, rows, *, meta):
            self.rows.setdefault((dataset, day, version), {}).update(
                (row["chunk_no"], dict(row)) for row in rows)

    from engine_core.data_pipeline import redis_day_view
    monkeypatch.setattr(redis_day_view, "hot_view_expire_at", lambda day: 4070908800)
    redis, store, calls = Redis(), MemoryStore(), []

    def archive(dataset, day, version, raw, meta):
        calls.append((dataset, day, version, raw, meta))
        cold_archive.write_envelope(store, dataset, day, version, raw, meta)

    monkeypatch.setattr(cold_archive, "archive", archive)
    monkeypatch.setattr(cold_archive, "flush", lambda: True)
    deps = runner.TodayDeps(redis_snapshot=lambda _day: snapshot, clock=clock,
                            publish_hot=lambda manifest, rows: publish_hot_snapshot(manifest, rows, client=redis))
    versions = []
    for as_of in ("2026-10-28T15:00:01+08:00", "2026-10-28T15:00:10+08:00"):
        code, response = runner.run({"data_date": DAY, "as_of": as_of,
                                     "args": {"tier": "redis", "failure_fallback": "none"}},
                                    tmp_path, deps=deps)
        assert code in (0, 10)
        versions.append(response["detail"]["version"])
    assert versions[0] != versions[1]
    assert len(calls) == 2
    assert {(name, day, version) for name, day, version, _, _ in calls} == {
        ("limit_up_pool_today", DAY, version) for version in versions}
    assert set(store.rows) == {("limit_up_pool_today", DAY, version) for version in versions}
    as_ofs = set()
    for name, day, version, raw, meta in calls:
        key = f"core:cache:data:{name}:{day}:{version}"
        assert redis.values[key].encode() == raw
        assert cold_archive.read_envelope(name, day, version, store=store) == raw
        view = json.loads(raw)
        assert view == meta and view["version"] == version
        as_ofs.add(view["as_of"])
        rows = view["rows"]
        assert rows
        payload = b"\n".join(canonical_json(row) for row in rows) + b"\n"
        spec = dataset_contract.apply_provider_overrides(load_spec(name), view["provider"])
        report = dataset_contract.Report(name, day, tmp_path)
        dataset_contract._check_manifest(report, name, day, view, view, rows, payload, spec)
        dataset_contract._check_rows(report, day, view, rows, spec)
        dataset_contract._check_coverage(report, None, day, view, rows, spec)
        dataset_contract._check_idempotency(report, view, rows, payload, spec)
        assert report.passed, report.summary()
    assert as_ofs == {"2026-10-28T15:00:01+08:00", "2026-10-28T15:00:10+08:00"}


def test_wencai_budget_is_one_request_and_redis_failure_does_not_poll(tmp_path):
    _replay_catalog(tmp_path)
    snapshot = _raw("q2_limit_up_pool_today_2026-10-28_0702.json")
    response = _wencai_response()
    calls = []
    from engine_core.runtime_state import StateStore
    from tests.memory_redis import MemoryRedis
    redis = MemoryRedis()
    deps = runner.TodayDeps(
        redis_snapshot=lambda _day: snapshot,
        wencai_snapshot=lambda _day: calls.append(_day) or response,
        clock=lambda: datetime.fromisoformat("2026-10-28T15:20:01+08:00"),
        publish_hot=lambda _manifest, _rows: {"status": "offline_replay"},
        state=StateStore(redis))
    request = {"data_date": DAY, "as_of": "2026-10-28T15:20:00+08:00",
               "args": {"tier": "close_confirm", "wencai_confirmation": True,
                        "wencai_min_interval_seconds": 1800, "wencai_max_requests_per_day": 1}}
    code, first = runner.run(request, tmp_path, deps=deps)
    assert code in (0, 10)
    assert first["detail"]["request_count"] == 1
    code, second = runner.run(request, tmp_path, deps=deps)
    assert code == 40 and second["error_code"] == "WENCAI_THROTTLED"
    assert calls == [DAY]
    key = f"core:provider:wencai_today:{DAY}"
    assert key in redis.values and 0 < redis.ttl(key) <= 3 * 86400            # the daily budget lives in Redis...
    assert not (tmp_path / "control").exists()                                 # ...not in a control/ file

    early_calls = []
    early_deps = runner.TodayDeps(
        redis_snapshot=lambda _day: (_ for _ in ()).throw(SourceUnavailable("offline")),
        wencai_snapshot=lambda _day: early_calls.append(_day) or response,
        clock=lambda: datetime.fromisoformat("2026-10-28T15:19:59+08:00"))
    code, early = runner.run(request, tmp_path / "early-window", deps=early_deps)
    assert code == 40 and early["error_code"] == "WENCAI_WINDOW_CLOSED"
    assert early_calls == []

    offline = runner.TodayDeps(
        redis_snapshot=lambda _day: (_ for _ in ()).throw(SourceUnavailable("offline")),
        wencai_snapshot=lambda _day: pytest.fail("Redis tier must not call WenCai"), clock=deps.clock)
    code, failed = runner.run({"data_date": DAY, "as_of": "2026-10-28T15:10:00+08:00",
                               "args": {"tier": "redis", "failure_fallback": "none"}},
                              tmp_path / "offline", deps=offline)
    assert code == 75 and failed["error_code"] == "Q2_UNAVAILABLE"

    fallback_deps = runner.TodayDeps(
        redis_snapshot=lambda _day: (_ for _ in ()).throw(SourceUnavailable("offline")),
        wencai_snapshot=lambda _day: response, clock=deps.clock,
        publish_hot=lambda _manifest, _rows: {"status": "offline_replay"},
        state=StateStore(MemoryRedis()))                                   # a fresh budget, like the fresh root
    code, fallback = runner.run(request, tmp_path / "configured-close-fallback", deps=fallback_deps)
    assert code == 0 and fallback["detail"]["business_status"] == "FORMAL"


def test_schedule_has_redis_steps_aligned_and_one_close_wencai_event():
    schedule_path = ROOT / "src/engine_core/guardian/schedule.json"
    schedule = json.loads(schedule_path.read_text(encoding="utf-8"))
    native = json.loads((ROOT / "native/guardiand/testdata/schedule.json").read_text(encoding="utf-8"))
    assert schedule == native
    events = schedule["events"]
    today = [event for event in events if event.get("args", {}).get("dataset") == "limit_up_pool_today"]
    redis = [event for event in today if event["args"].get("tier") == "redis"]
    close = [event for event in today if event["args"].get("tier") == "close_confirm"]
    timeline = json.loads((ROOT / "src/engine_core/guardian/timeline.json").read_text(encoding="utf-8"))
    sampled = {run["id"]: point["at"] for point in timeline["timeline"] for run in point["run"]
               if run["fn"] == "limit_up_today"}
    # the Redis sampling points are defined in timeline.json; since C583 they are independent of the kaipan_hot ones
    assert sampled and {event["event_id"]: event["at"] for event in redis} == sampled
    assert all(event["cost"] == "light" and event["max_attempts"] == 3 and
               event["retry_backoff"] == "1s" and event["args"]["failure_fallback"] == "none" for event in redis)
    assert all("wencai" not in json.dumps(event["args"]).lower() for event in redis)
    assert len(close) == 1 and close[0]["at"] == "15:20:00"
    assert close[0]["max_attempts"] == 1 and close[0]["args"]["wencai_min_interval_seconds"] >= 1800
    assert close[0]["args"]["wencai_max_requests_per_day"] == 1


@pytest.mark.parametrize('failure', ['missing', 'wrong_date', 'stale', 'connections'])
def test_kpl_failure_falls_back_to_recorded_q2(tmp_path, failure):
    from copy import deepcopy
    snapshot = _raw('kpl_zt_live_2026-12-10_close.json')
    q2 = _raw('q2_limit_up_pool_today_2026-10-28_0702.json')
    now = datetime.fromisoformat('2026-10-28T15:00:01+08:00')
    bad = deepcopy(snapshot)
    bad['trade_date'] = DAY
    bad['updated_at'] = '2026-10-28T14:59:00+08:00'
    if failure == 'wrong_date':
        bad['trade_date'] = snapshot['trade_date']
    if failure == 'connections':
        bad['updated_at'] = now.isoformat()
        bad['conns_2120_ok'] = 4
    def get_kpl(_):
        if failure == 'missing':
            raise SourceUnavailable('offline')
        return bad
    published = []
    deps = runner.TodayDeps(kpl_zt_snapshot=get_kpl, redis_snapshot=lambda _: q2,
                            clock=lambda: now,
                            publish_hot=lambda m, r: published.append(m) or {'status': 'readonly_probe'})
    code, result = runner.run({'data_date': DAY, 'as_of': now.isoformat(), 'args': {'tier': 'redis'}}, tmp_path, deps=deps)
    assert code in (0, 10), result
    assert [(a['provider'], a['result']) for a in published[0]['provider_attempts']] == [
        ('kpl_2120_live', 'ERROR'), ('redis_q2', 'ACCEPTED')]


def test_double_failure_falls_back_to_recorded_wencai(tmp_path):
    from engine_core.runtime_state import StateStore
    from tests.memory_redis import MemoryRedis
    now = datetime.fromisoformat('2026-10-28T15:20:01+08:00')
    def unavailable(_):
        raise SourceUnavailable('offline')
    published = []
    deps = runner.TodayDeps(kpl_zt_snapshot=unavailable, redis_snapshot=unavailable,
                            wencai_snapshot=lambda _: _wencai_response(), clock=lambda: now,
                            state=StateStore(MemoryRedis()),
                            publish_hot=lambda m, r: published.append(m) or {'status': 'readonly_probe'})
    code, result = runner.run({'data_date': DAY, 'as_of': now.isoformat(),
                               'args': {'tier': 'redis', 'failure_fallback': 'wencai'}}, tmp_path, deps=deps)
    assert code == 10, result
    assert published[0]['provider'] == 'wencai'
    assert published[0]['provider_attempts'][0]['result'] == 'ERROR'
    assert published[0]['provider_attempts'][-1]['result'] == 'ACCEPTED'


def test_kpl_reader_rejects_incomplete_connections():
    from tests.memory_redis import MemoryRedis
    from engine_core.data_pipeline.providers.limit_up_today_sources import read_kpl_zt_live_snapshot
    snapshot = _raw('kpl_zt_live_2026-12-10_close.json')
    snapshot['conns_2120_ok'] = 4
    redis = MemoryRedis()
    redis.set('core:kpl:zt_live:2026-12-10', json.dumps(snapshot))
    with pytest.raises(SourceUnavailable):
        read_kpl_zt_live_snapshot('2026-12-10', client=redis)


def test_auction_skips_kpl_and_publishes_q2(tmp_path):
    q2 = _raw('q2_limit_up_pool_today_2026-10-28_0702.json')
    now = datetime.fromisoformat('2026-10-28T09:21:00+08:00')
    # Replay a captured limit-up quote with its timestamp aligned to the auction cutoff.
    quote = dict(q2['hashes']['000554'])
    quote['ts'] = int(now.timestamp() * 1000)
    q2 = {'active_symbols': ['000554'], 'hashes': {'000554': quote}}
    published = []
    deps = runner.TodayDeps(kpl_zt_snapshot=lambda _: pytest.fail('KPL used during auction'),
                            redis_snapshot=lambda _: q2, clock=lambda: now,
                            publish_hot=lambda m, r: published.append(m) or {'status': 'readonly_probe'})
    code, result = runner.run({'data_date': DAY, 'as_of': now.isoformat(), 'args': {'tier': 'redis'}}, tmp_path, deps=deps)
    assert code in (0, 10), result
    assert [(a['provider'], a['result']) for a in published[0]['provider_attempts']][:2] == [
        ('kpl_2120_live', 'SKIPPED'), ('redis_q2', 'ACCEPTED')]


def test_kpl_wencai_close_merge(tmp_path):
    from engine_core.runtime_state import StateStore
    from tests.memory_redis import MemoryRedis
    snapshot = _raw('kpl_zt_live_2026-12-10_close.json')
    # Align the recorded post-close snapshot to exercise the 15:20 branch deterministically.
    snapshot['updated_at'] = '2026-12-10T15:20:00+08:00'
    now = datetime.fromisoformat(snapshot['updated_at'])
    records = [{key.replace('[20261028]', '[20261210]'): value for key, value in row.items()}
               for row in _raw('wencai_limit_up_pool_today_2026-10-28_0702.json')]
    wencai = core.parse_wencai_pool(records, '2026-12-10')
    kpl = core.build_kpl_live_pool('2026-12-10', now, snapshot)['rows']
    expected = core.merge_confirmations(kpl, wencai['rows'], '2026-12-10', now)
    overlap = set(r['symbol'] for r in kpl) & set(r['symbol'] for r in wencai['rows'])
    assert overlap
    symbol = next(s for s in sorted(overlap) if next(r for r in wencai['rows'] if r['symbol'] == s)['final_limit_time'] is not None)
    source = next(r for r in kpl if r['symbol'] == symbol)
    wc = next(r for r in wencai['rows'] if r['symbol'] == symbol)
    merged = next(r for r in expected['rows'] if r['symbol'] == symbol)
    assert merged['wencai_confirmed'] is True
    assert merged['open_count'] == wc['open_count'] and merged['final_limit_time'] == wc['final_limit_time']
    assert merged['zt_reason'] == source['zt_reason'] and merged['max_seal_amount'] == source['max_seal_amount']
    response = {'records': records, 'reported_total': len(records), 'request_count': 1, 'complete': True, 'truncated': False}
    published = []
    deps = runner.TodayDeps(kpl_zt_snapshot=lambda _: snapshot, wencai_snapshot=lambda _: response,
                            clock=lambda: now, state=StateStore(MemoryRedis()),
                            publish_hot=lambda m, r: published.append((m, r)) or {'status': 'readonly_probe'})
    code, result = runner.run({'data_date': '2026-12-10', 'as_of': now.isoformat(),
                               'args': {'tier': 'close_confirm', 'wencai_confirmation': True}}, tmp_path, deps=deps)
    assert code in (0, 10), result
    assert published[0][0]['provider'] == 'kpl_2120_live'
    assert next(r for r in published[0][1] if r['symbol'] == symbol) == merged
