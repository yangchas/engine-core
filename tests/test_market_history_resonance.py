from engine_core.strategy_engine.adapters import _cache_available_by


def test_historical_cache_publication_cutoff():
    records = [{'available_at': '2026-11-17T19:00:00+08:00'},
               {'available_at': '2026-11-26T18:57:23+08:00'},
               {'available_at': None}, {'available_at': '2026-11-17T19:00:00'}]
    assert _cache_available_by(records, '2026-11-18T09:25:00+08:00') == records[:1]
