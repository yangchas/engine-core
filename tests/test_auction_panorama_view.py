import pytest
from engine_core.auction_panorama_view import render_auction_email_digest, render_auction_panorama


def test_panorama_view_renders_two_complete_tables_and_preserves_unknowns():
    panorama = {
        "schema": "auction_panorama_v1", "trade_date": "2026-10-16",
        "asof": "2026-10-16T09:26:00+08:00",
        "overview": {
            "auction_amount_yi": 137.889, "amount_multiple_64d": {"value": 0.9752,
                "percentile": 0.4286, "sample_n": 14, "window_n": 64,
                "basis": "REPLAY_EVENT_TIME", "status": "PARTIAL"},
            "up_ratio": {"numerator": 4617, "denominator": 5119, "ratio": 0.902},
            "market_median_pct": 1.2,
            "yesterday_limit_high_open": {"numerator": 20, "denominator": 36},
            "yesterday_vs_market_pp": -34.6378, "verified_seal_sum_yuan": 4685868597,
            "verified_seal_scope": "7/7", "verified_seal_label": "回放·按事件时间",
            "market_structure": "有效价格上涨4617/5119；中位涨幅1.20%"},
        "plates": [{"plate_name": "示例板块", "member_count": 5, "small_count": 5,
            "medium_count": 0, "large_count": 0, "amount_yuan": 1000,
            "amount_share": 0.5, "equal_weight_pct": 2.0, "up_count": 3,
            "valid_price_n": 5, "top1_share": 0.7, "hot_rank": None,
            "stocks": [{"symbol": "000001", "name": "示例股", "pct_change": 2.0,
                "auction_amount_yuan": 1000, "amount_rank": 1, "amount_top50": True,
                "yesterday_streak": 2, "seal_amount_yuan": None, "seal_rank": "UNKNOWN",
                "extremes": ["额Top50"]}]}],
        "yesterday_ladder": [{"yesterday_streak": 2, "count": 1, "buckets": [{
            "reason": "未知", "count": 1, "auction_amount_yuan": 1000,
            "layer_amount_share": 1.0, "high_open_ratio": 1.0, "low_open_ratio": 0.0,
            "median_pct": 2.0, "verified_seal_amount_yuan": None,
            "stocks": [{"symbol": "000001", "name": "示例股", "pct_change": 2.0,
                "auction_amount_yuan": 1000, "amount_rank": 1, "amount_top50": True,
                "seal_amount_yuan": None, "seal_rank": "UNKNOWN", "primary_reason": "未知",
                "promotion_status": "PROVISIONAL", "extremes": []}]}]}],
        "extremes": {"footer": "最大低开 000001 -2.00%"},
        "lineage": {"hot_plate_ranks": "PROVIDED", "hot_rank_basis": "POSTHOC_DEV"},
        "quickbrief": {"lines": ["09:26 竞价速览 | 测试", "市场普遍高开"]},
    }
    html, plain = render_auction_panorama(panorama)
    assert html.count('role="table"') == 2
    assert "额Top50" in html and "额Top50" in plain
    assert "回放·按事件时间" in html and "回放·按事件时间" in plain
    assert "封单金额/名次待核实" not in html + plain
    assert "开盘啦热板名次：—" in html + plain
    assert "POSTHOC_DEV" in html + plain
    assert "收盘后回溯，非09:26快照，仅供开发评估" in html + plain
    assert "金额待核实" not in html + plain
    assert "09:26 竞价速览 | 测试" in html + plain
    assert "市场普遍高开" in html + plain
    assert "<details" not in html and "000001" not in html
    assert "基线样本14/64（样本不足，仅参考）" in plain
    assert "0.98倍 / 42.9分位" not in plain
    assert "规则一句话：" in plain
    assert "昨日涨停高开率55.6%低于市场90.2%" in plain
    assert "市场结构" not in plain
    assert "成员涨幅中位数" in plain
    assert "本层占比" not in plain
    assert "附件" not in html + plain
    assert "完整明细已存档于 Core 报告目录" in html + plain


def test_posthoc_hot_coverage_and_readable_amounts_and_selection_reasons():
    product = {"lineage": {"hot_rank_basis": "POSTHOC_DEV"}, "plates": [
        {"plate_name": "强势板块", "selection_reasons": ["强", "金额Top3"],
         "amount_yuan": 123456789, "stocks": [
             {"name": "普通股", "pct_change": 1, "auction_amount_yuan": 120000000,
              "amount_rank": 1, "seal_amount_yuan": None, "seal_rank": "UNKNOWN",
              "extremes": ["Top1金额占比"]},
             {"name": "涨停股", "pct_change": 10, "auction_amount_yuan": 250000,
              "amount_rank": 10, "seal_amount_yuan": 12345678, "seal_rank": 2,
              "extremes": []}]}], "yesterday_ladder": []}
    html, plain = render_auction_panorama(product)
    assert "收盘后回溯，非09:26快照，仅供开发评估" in plain
    assert "热榜覆盖 0/1" in plain
    assert "预览覆盖0/10" not in plain
    assert "覆盖分母为本页选中板块" in plain
    assert "未收录于热榜计为 —" in html + plain
    assert "封单金额/名次待核实" not in plain
    assert "1.20亿" in plain and "1.23亿" in plain
    assert "Top1金额占比" not in plain
    assert "选择：强/金额Top3" in plain


def test_seal_summary_scopes_are_explicit_and_hot_coverage_is_single_source():
    product = {"overview": {"verified_seal_sum_yuan": 4_686_000_000,
        "verified_seal_scope": "7/7", "yesterday_pool_verified_seal_n": 3,
        "yesterday_pool_verified_seal_sum_yuan": 1_424_000_000,
        "yesterday_pool_market_share": .304}, "plates": [
            {"plate_name": "甲", "hot_rank": 1, "stocks": []},
            {"plate_name": "乙", "hot_rank": None, "stocks": []}],
        "yesterday_ladder": []}
    _html, plain = render_auction_panorama(product)
    assert "竞价双侧封单合计：46.86亿（核实 7/7" in plain
    assert "全市场已核实封单 7 只、合计 46.86亿" in plain
    assert "昨日涨停池内已核实封单 3 只、合计 14.24亿" in plain
    assert "占全市场 30.4%" in plain
    assert "热榜覆盖 1/2" in plain
    assert "预览覆盖0/10" not in plain
    rule = plain.split("规则一句话：", 1)[1].splitlines()[0]
    assert "封单合计" not in rule
    assert "（（" not in rule


def test_ready_baseline_keeps_multiple_and_partial_baseline_is_gray():
    product = {"trade_date": "2026-10-16", "overview": {
        "auction_amount_yi": 10,
        "amount_multiple_64d": {"value": 1.25, "percentile": .5, "sample_n": 64,
            "window_n": 64, "status": "READY"}}, "plates": [], "yesterday_ladder": []}
    _html, ready = render_auction_panorama(product)
    assert "1.25倍 / 50.0分位" in ready
    product["overview"]["amount_multiple_64d"].update({"sample_n": 8, "status": "PARTIAL"})
    html, partial = render_auction_panorama(product)
    assert "1.25倍 / 50.0分位" not in partial
    assert "基线样本8/64（样本不足，仅参考）" in partial
    assert "color:#98a2b3" in html


def test_unverified_promotion_is_displayed_as待核实():
    product = {"overview": {"yesterday_pool_auction_amount_yuan": 100000000,
        "yesterday_pool_market_share": .2, "yesterday_pool_open_counts": {"high": 1, "flat": 1, "low": 1},
        "yesterday_pool_open_valid_n": 3, "multi_board_mean_auction_amount_yuan": 20000000,
        "first_board_mean_auction_amount_yuan": 10000000,
        "multi_to_first_board_mean_multiple": 2, "yesterday_pool_worst_two": [
            {"symbol": "000001", "name": "最弱股", "pct_change": -5}],
        "yesterday_pool_verified_seal_n": 2, "yesterday_pool_verified_seal_sum_yuan": 300000000},
        "plates": [], "yesterday_ladder": [{"yesterday_streak": 1, "count": 1,
        "buckets": [{"reason": "原因", "count": 3, "provisional_promotion_count": 1,
            "unverified_promotion_count": 1, "not_promoted_count": 1, "stocks": [
                {"symbol": "000001", "promotion_status": "UNVERIFIED", "pct_change": 10.0,
                 "primary_reason": "原因未核实", "related_theme": "冰雪产业"},
                {"symbol": "000002", "promotion_status": "NOT_PROMOTED", "pct_change": 8.3},
                {"symbol": "000003", "promotion_status": "PROVISIONAL", "pct_change": 8.3,
                 "at_official_limit": True}]}]}]}
    html, plain = render_auction_panorama(product)
    assert "待核实" in html + plain
    assert "未晋级迹象" in html + plain
    assert "封单金额/名次待核实" in html + plain
    assert "原因未核实" in html + plain and "关联板块：冰雪产业" in html + plain
    assert "昨日涨停池竞价额 1.00亿" in plain
    assert "高/平/低开 1/1/1" in plain and "未控制流动性" in plain
    assert "最弱股 -5.00%" in plain and "昨日涨停池内已核实封单 2 只、合计 3.00亿" in plain


def test_c302_digest_two_tables_six_blocks_and_only_authorized_stock_names():
    product = {"trade_date": "2026-10-16", "asof": "2026-10-16T09:26:00+08:00",
        "overview": {"auction_amount_yi": 10, "up_ratio": {"ratio": .5},
            "market_median_pct": 0, "yesterday_pool_n": 4, "yesterday_pool_open_valid_n": 4,
            "yesterday_pool_open_counts": {"high": 2, "flat": 1, "low": 1},
            "yesterday_pool_high_open_gap_pp": 5, "yesterday_pool_market_share": .2,
            "yesterday_pool_median_pct": .8, "yesterday_limit_down": {"status": "UNVERIFIED"},
            "extreme_threshold_pp_v1": 3.0,
            "relay_thresholds_v1": {"min_n": 3, "strong_pp": 15, "weak_pp": -15},
            "amount_multiple_64d": {"sample_n": 64, "window_n": 64},
            "market_extremes": {"highest": {"name": "极值股", "symbol": "000001", "pct_change": 5,
                "auction_amount_yuan": 100000, "amount_rank": 1, "limit_mark": "涨停封"},
                "lowest": None, "verified_seal_max": {"name": "封单股", "symbol": "000002",
                    "seal_amount_yuan": 300000, "seal_rank": 1, "amount_rank": 2}},
            "yesterday_pool_high_boards": [{"name": "高标股", "yesterday_streak": 3,
                "primary_reason": "题材", "pct_change": 2, "auction_amount_yuan": 200000,
                "amount_rank": 2}],
            "yesterday_reason_buckets": [{"reason": "题材", "count": 3, "highest_streak": 3,
                "open_counts": {"high": 2, "flat": 0, "low": 1}, "median_pct": 1,
                "provisional_n": 1, "not_promoted_n": 1, "unverified_n": 1,
                "willingness": "分歧", "auction_amount_yuan": 200000,
                "market_amount_share": .02, "extremes": {"strongest": None, "weakest": None}}]},
        "plates": [{"plate_id": "P", "plate_name": "题材", "selection_reasons": ["强"],
            "count": 3, "valid_price_count": 3, "amount_yuan": 200000, "market_share": .02,
            "member_median_pct": 1, "up_count": 2, "up_ratio": 2/3,
            "distribution": {"ge_3_n": 0, "zero_to_3_n": 2, "lt_0_n": 1, "valid_n": 3, "majority": "0~+3%"},
            "dispersion_p75_p25_pp": 1.5, "extremes": {"strongest": None, "weakest": None},
            "yesterday_relay": {"n": 3, "open_counts": {"high": 2, "flat": 0, "low": 1},
                "provisional_n": 1, "not_promoted_n": 1, "unverified_n": 1, "willingness": "分歧"},
            "verified_seal_n": 1, "verified_seal_amount_yuan": 300000,
            "seal_extreme": {"name": "封单股", "seal_amount_yuan": 300000, "seal_rank": 1, "amount_rank": 2},
            "stocks": [{"name": "不应出现股", "symbol": "000003"}]}]}
    quickbrief = {"email_lines": ["结论:题材接力意愿分歧；高标有拟晋级迹象"],
                  "metrics": {"market": {"auction_amount_yuan": 1_000_000_000}}}
    html, plain = render_auction_email_digest(product, quickbrief, completeness="READY")
    assert html.count('role="table"') == 2
    assert "昨日整批统计" in html and "昨日跌停:待核实" in html
    assert "题材横向对比" in html and "昨日涨停×题材 接力意愿" in html
    assert all(name in html for name in ("极值股", "封单股", "高标股"))
    assert "不应出现股" not in html
    assert "明显极值：距题材中位≥3.00pp" in html
    assert "明显分化：P75−P25≥4.0pp" in html
    assert "偏弱=高开率低于市场≥15pp" in html
    assert "离散度—" in plain
    assert len(html.encode()) <= 30_000
    assert "<script" not in html.lower() and "https://" not in html.lower()
    assert len(plain.split("\n\n")) == 5
    assert "<span" not in plain and "</span>" not in plain
    assert "分档≥+3%" in plain
    assert html.count("高标股 · 昨3板") == 1
    assert "高标股 · 昨3板" in html
    assert html.index("① 题材横向对比") < html.index("② 昨日涨停×题材 接力意愿") < html.index("高标与封单极值")


def test_c1254_real_panorama_streak_and_seal_labels():
    import json
    from pathlib import Path

    # C1253 independently recomputed 2板 1.59%/4.53%, 3板 1.31%/2.49%.
    fixture = Path(__file__).parent / 'fixtures' / 'real' / 'c1254'
    product = json.loads((fixture / 'panorama.json').read_text())['panorama']
    _, plain = render_auction_panorama(product)
    assert '2板：均涨 1.59%' in plain
    assert '加权 4.53%' in plain
    assert '3板：均涨 1.31%' in plain
    assert '加权 2.49%' in plain
    assert '605255' in plain and '缺失' in plain
    assert '昨日热板溢价' in plain and 'UNKNOWN' in plain
    assert '竞价涨停封单合计：UNKNOWN' in plain
    assert '竞价跌停封单合计：UNKNOWN' in plain


@pytest.fixture
def sample_theme_and_health_product():
    return {
        "trade_date": "2026-10-16",
        "asof": "2026-10-16T09:26:00+08:00",
        "overview": {
            "auction_amount_yi": 10, "up_ratio": {"ratio": .5},
            "market_median_pct": 0, "yesterday_pool_n": 4, "yesterday_pool_open_valid_n": 4,
            "yesterday_pool_open_counts": {"high": 2, "flat": 1, "low": 1},
            "yesterday_pool_high_open_gap_pp": 5, "yesterday_pool_market_share": .2,
            "yesterday_pool_median_pct": .8, "yesterday_limit_down": {"status": "UNVERIFIED"},
            "extreme_threshold_pp_v1": 3.0,
            "relay_thresholds_v1": {"min_n": 3, "strong_pp": 15, "weak_pp": -15},
            "amount_multiple_64d": {"sample_n": 64, "window_n": 64, "status": "READY"},
            "market_extremes": {
                "highest": {"name": "极值股", "symbol": "000001", "pct_change": 5, "auction_amount_yuan": 100000, "amount_rank": 1},
                "lowest": None,
                "verified_seal_max": None,
            },
            "yesterday_limit_high_open": {"numerator": 10, "denominator": 20},
            "yesterday_vs_market_pp": 0,
            "verified_seal_sum_yuan": 100000000,
            "verified_seal_scope": "5/5",
            "yesterday_pool_high_boards": [],
            "yesterday_reason_buckets": [],
        },
        "plates": [],
        "yesterday_ladder": [],
        "theme_buckets": {
            "status": "available",
            "top_amount": [
                {
                    "name": "银行", "plate_code": "881155", "auction_count": 42,
                    "member_count": 42, "amount_yuan": 155184800, "market_amount_share": 0.05,
                    "mean_change_bp": 35.0, "limit_up_count": 1, "limit_down_count": 0
                }
            ],
            "themes": []
        },
        "plate_reference_health": {
            "status": "OK",
            "plate_count": 1522,
            "coverage": 1.0,
            "healed": False
        }
    }


def test_render_auction_email_digest_with_theme_buckets_and_plate_health(sample_theme_and_health_product):
    product = sample_theme_and_health_product
    quickbrief = {"email_lines": ["结论:题材接力意愿分歧；高标暂无可核实高标"],
                  "metrics": {"market": {"auction_amount_yuan": 1_000_000_000}}}
    html, plain = render_auction_email_digest(product, quickbrief, completeness="READY")
    assert html.count('role="table"') == 3
    assert "③ 热点题材竞价分桶" in html
    assert "③热点题材竞价分桶[热榜成份股×盘前映射]：" in plain
    assert "①题材横向对比[开盘啦全景板块]：" in plain
    assert "银行" in html and "银行" in plain
    assert "板块映射:OK(1522板块/覆盖100.0%)" in html
    assert "板块映射:OK(1522板块/覆盖100.0%)" in plain
    assert len(html.encode()) <= 30_000
    assert len(plain.split("\n\n")) == 6


def test_render_auction_email_digest_with_degraded_theme_buckets():
    product = {
        "trade_date": "2026-10-16",
        "overview": {},
        "plates": [],
        "theme_buckets": {
            "status": "unavailable"
        }
    }
    quickbrief = {"email_lines": []}
    html, plain = render_auction_email_digest(product, quickbrief)
    assert "热点题材分桶未就绪: unavailable" in html
    assert "热点题材分桶未就绪(unavailable)" in plain


def test_render_auction_panorama_with_theme_buckets_and_plate_health(sample_theme_and_health_product):
    product = sample_theme_and_health_product
    html, plain = render_auction_panorama(product)
    assert html.count('role="table"') == 2
    assert "① 热点题材竞价分桶" in html
    assert "[热榜成份股×盘前映射]" in html
    assert "[热榜成份股×盘前映射]" in plain
    assert "热点题材竞价分桶" in plain and "[热榜成份股×盘前映射]" in plain
    assert "银行" in html and "银行" in plain
    assert "板块映射：OK · 板块 1522 个 · 覆盖率 100.0%" in html
    assert "板块映射：OK · 板块 1522 个 · 覆盖率 100.0%" in plain


def test_render_auction_theme_buckets_top10_and_seals():
    themes = [
        {
            "name": f"题材{i}", "plate_code": f"80000{i}", "rank": i, "strength": 100 - i * 10,
            "auction_count": 20 + i, "member_count": 25 + i, "amount_yuan": (15 - i) * 1e7,
            "market_amount_share": 0.03, "weighted_mean_change_bp": 120.0 - i * 20,
            "mean_change_bp": 50.0 - i * 10, "strong_count": 5, "middle_count": 15, "weak_count": i,
            "limit_up_count": 1 if i <= 3 else 0, "limit_down_count": 1 if i >= 8 else 0,
            "amount_top3_share": 0.35,
        }
        for i in range(1, 15)
    ]
    themes[0]["up_ratio"] = 0.654
    themes[0]["top1_name"] = "测试龙头"
    themes[0]["top1_share"] = 0.35
    seals = [
        {
            "symbol": "000593", "name": "德龙汇能", "side": "limit_up", "seal_amount_yuan": 42140880.0,
            "assignment": {"primary_theme": {"name": "天然气"}},
        },
        {
            "symbol": "002420", "name": "大型科技", "side": "limit_down", "seal_amount_yuan": 33955133.0,
            "assignment": {"primary_theme": {"name": "机器人概念"}},
        }
    ]
    product = {
        "trade_date": "2026-11-23",
        "asof": "09:26",
        "overview": {},
        "plates": [{"plate_name": "题材1", "plate_id": "800001"}],
        "yesterday_ladder": [],
        "theme_buckets": {
            "status": "available",
            "themes": themes,
            "seals": seals
        }
    }
    quickbrief = {"email_lines": ["结论:热点活跃"], "metrics": {"market": {"auction_amount_yuan": 1_000_000_000}}}
    html, plain = render_auction_email_digest(product, quickbrief, completeness="READY")
    assert html.count('role="table"') == 3
    assert len(html.encode()) <= 30_000
    assert len(plain.split("\n\n")) == 6
    # Top 10 are present, 11th is truncated
    assert "题材1" in html and "题材10" in html
    assert "题材11" not in html
    # Rank badges
    assert "#1" in html and "#2" in html and "#3" in html
    # Structure and seals
    assert "5强" in html and "15平" in html
    assert "德龙汇能" in html and "天然气" in html
    # Up ratio and Top1 metrics in Table ③
    assert "红盘65.4%" in html and "红盘65.4%" in plain
    assert "测试龙头" in html and "Top1:测试龙头" in plain
    # C1544 additions: behavior tags, resonance, and dual-side seal extreme comparison
    assert "①共振" in html and "①全景共振" in plain
    assert "平稳分化" in html or "剧烈分化" in html
    assert "🔴买方涨停极值" in html and "🟢卖方跌停核按钮" in html
    assert "🔴买方涨停极值" in plain and "🟢卖方跌停核按钮" in plain


def test_render_auction_theme_buckets_curated_filters_geography():
    themes = [
        {"name": "商业航天", "plate_code": "801843", "rank": 1, "auction_count": 500, "member_count": 500, "amount_yuan": 17e8, "weighted_mean_change_bp": 120.0, "strong_count": 30, "middle_count": 400, "weak_count": 70},
        {"name": "内蒙古自治区", "plate_code": "801742", "rank": 2, "auction_count": 23, "member_count": 23, "amount_yuan": 1.9e8, "weighted_mean_change_bp": 31.0, "strong_count": 3, "middle_count": 10, "weak_count": 10},
        {"name": "天津自贸区", "plate_code": "801417", "rank": 3, "auction_count": 14, "member_count": 14, "amount_yuan": 6e6, "weighted_mean_change_bp": 66.0, "strong_count": 1, "middle_count": 5, "weak_count": 8},
        {"name": "黄金", "plate_code": "801048", "rank": 4, "auction_count": 87, "member_count": 87, "amount_yuan": 6.7e8, "weighted_mean_change_bp": 110.0, "strong_count": 15, "middle_count": 60, "weak_count": 12},
    ]
    product = {
        "trade_date": "2026-11-23",
        "asof": "09:26",
        "overview": {},
        "plates": [],
        "yesterday_ladder": [],
        "theme_buckets": {
            "status": "available",
            "themes": themes,
            "seals": []
        }
    }
    quickbrief = {"email_lines": ["结论:热点活跃"], "metrics": {"market": {"auction_amount_yuan": 1_000_000_000}}}
    html, plain = render_auction_email_digest(product, quickbrief, completeness="READY")
    assert "商业航天" in html and "黄金" in html
    assert "内蒙古自治区" not in html and "天津自贸区" not in html
    assert "内蒙古自治区" not in plain and "天津自贸区" not in plain






def test_c1566_real_replay_seals_and_quickbrief():
    import gzip
    import json
    from pathlib import Path
    from engine_core.auction_quickbrief import build_auction_quickbrief
    from engine_core.auction_panorama_view import _streak_and_hot_conclusions

    root = Path('/home/exedev/core-data')
    report = root / 'reports/2026-11-24/auction_0926/auction_panorama.json'
    paths = list((root / 'auction_stock_facts/trade_date=2026-11-24').rglob('rows.jsonl.gz'))
    if not report.exists() or not paths:
        pytest.skip('2026-11-24 real data unavailable')
    product = json.loads(report.read_text())['panorama']
    with gzip.open(paths[0], 'rt') as stream:
        rows = [json.loads(line) for line in stream]
    pool = [{'symbol': stock['symbol'], 'lb_days': layer['yesterday_streak']}
            for layer in product['yesterday_ladder'] if layer['yesterday_streak'] >= 2
            for bucket in layer['buckets'] for stock in bucket['stocks']]
    result = build_auction_quickbrief({'rows': rows}, plate_members=[], yesterday_pool=pool)
    assert result['metrics']['multi_board']['sealed_next_board_n'] == 5
    seals = product['theme_buckets']['seals']
    up = [s for s in seals if s.get('side') == 'limit_up' and (s.get('seal_amount_yuan') or s.get('amount_yuan'))]
    down = [s for s in seals if s.get('side') == 'limit_down' and (s.get('seal_amount_yuan') or s.get('amount_yuan'))]
    line = _streak_and_hot_conclusions(product)[-1]
    assert 'UNKNOWN' not in line and f'（{len(up)}只）' in line and f'（{len(down)}只）' in line
    from engine_core.auction_panorama_view import _render_theme_buckets_section
    html, _ = _render_theme_buckets_section(product["theme_buckets"])
    assert all(name not in html for name in ("海峡两岸", "次新股", "粤港澳"))


def test_c1566_real_theme_fallback_metrics_and_behavior():
    import json
    from pathlib import Path
    from engine_core.auction_theme_buckets import build_hot_theme_buckets
    from engine_core.auction_theme_cards import non_theme_reason
    from engine_core.auction_panorama_view import _render_theme_buckets_section, _theme_behavior_tag

    data = json.loads((Path(__file__).parent / 'fixtures/real/c1351/excerpt.json').read_text())
    hot = next(h for h in data['hot'] if h['event_id'] == 'kaipan_hot_092520')
    mapping = {s: [{k: v for k, v in plate.items() if k != 'plate_member_label'} for plate in plates]
               for s, plates in data['mapping'].items()}
    result = build_hot_theme_buckets(data['auction_0925'], mapping, hot['rows'], data['registry']['rows'],
                                    stock_names={r['symbol']: r.get('name') for r in data['stock_static']}, top_n_hot=243)
    theme = next(t for t in result['curated_themes'] if t['name'] == '银行')
    assert theme['top1_name'] and 0 <= theme['up_ratio'] <= 1
    assert all(non_theme_reason(n, extended=True) for n in ('海峡两岸', '次新股', '粤港澳'))
    assert all((t.get('top1_share') or 0) < .8 for t in result['curated_themes'])
    html, _ = _render_theme_buckets_section(result)
    assert all(n not in html for n in ('海峡两岸', '次新股', '粤港澳'))
    assert theme['top1_name'] in html
    cases = [({'mean_change_bp': 300, 'weighted_mean_change_bp': 310, 'up_ratio': .8, 'limit_up_count': 2}, '共振主升'),
             ({'mean_change_bp': 200, 'weighted_mean_change_bp': 210, 'up_ratio': .7, 'limit_up_count': 4}, '涨停潮'),
             ({'mean_change_bp': 100, 'weighted_mean_change_bp': 260, 'up_ratio': .5}, '大票领涨')]
    assert [_theme_behavior_tag(t)[0] for t, _ in cases] == [label for _, label in cases]


def test_c1567_real_ladder_matrix_funnel_and_themes():
    import json
    from pathlib import Path
    product = json.loads(Path('/home/exedev/core-data/reports/2026-11-24/auction_0926/auction_panorama.json').read_text())['panorama']
    from engine_core.auction_panorama_view import _render_ladder_theme_matrix
    html, text = _render_ladder_theme_matrix(product)
    for label in ('更高(昨≥4板)', '拟4板(昨3板)', '拟3板(昨2板)', '拟2板(昨1板)', '拟首板(今日新涨停)', '缺昨4板(断层)', '4/13', '11/130'):
        assert label in html and label in '\n'.join(text)
    pcb = html.split('data-theme="PCB"', 1)[1].split('</tr>', 1)[0]
    assert '中京电子' in pcb and '奥士康' in pcb
    assert '已省略' in html


def test_c1567_real_ladder_collapses_first_board_and_size():
    import json
    from pathlib import Path
    product = json.loads(Path('/home/exedev/core-data/reports/2026-11-24/auction_0926/auction_panorama.json').read_text())['panorama']
    from engine_core.auction_panorama_view import _render_ladder_theme_matrix
    html, _ = _render_ladder_theme_matrix(product)
    assert 'data-matrix="ladder-2d"' in html
    assert '已省略' in html
    assert len(render_auction_panorama(product)[0].encode()) < 90_000


def test_c1568_real_capital_flow():
    import gzip
    import json
    from pathlib import Path
    from engine_core.auction_panorama import build_auction_panorama

    root = Path('/home/exedev/core-data')
    product = json.loads((root / 'reports/2026-11-24/auction_0926/auction_panorama.json').read_text())['panorama']
    path = next((root / 'auction_stock_facts/trade_date=2026-11-24').rglob('rows.jsonl.gz'))
    with gzip.open(path, 'rt') as stream:
        rows = [json.loads(line) for line in stream]
    pool = [dict(stock, lb_days=layer['yesterday_streak'], primary_reason=bucket['reason'])
            for layer in product['yesterday_ladder'] for bucket in layer['buckets'] for stock in bucket['stocks']]
    names = {s['symbol']: s['name'] for p in product['plates'] for s in p.get('stocks', []) if s.get('name')}
    result = build_auction_panorama({'trade_date': '2026-11-24', 'asof': '2026-11-24T09:26:00+08:00', 'rows': rows},
                                    plate_members=[], yesterday_pool=pool, name_map=names)['capital_flow']
    assert result['top_amount'][0]['symbol'] == '300308'
    assert len(result['top_amount']) == 10 and len(result['rush_buy']) == 8
    assert all(s['at_official_limit'] is False and s['pct_change'] >= 5 for s in result['rush_buy'])
    assert [s['name'] for s in result['pool_nuclear'][:2]] == ['大东方', '好当家']
    amounts = sorted((r['auction_amount_yuan'] for r in rows if r.get('auction_amount_yuan', 0) > 0), reverse=True)
    assert result['style_preference']['top20_amount_share'] == pytest.approx(sum(amounts[:20]) / sum(amounts))
    assert result['style_preference']['big_ticket_1e_n'] == sum(x >= 1e8 for x in amounts)
    assert result['style_preference']['chinext_star_strong_n'] == sum(r['symbol'].startswith(('30', '688')) and r.get('valid_price') is True and r.get('pct_change') is not None and r['pct_change'] >= 5 for r in rows)


def test_c1568_real_historical_render_and_size():
    import json
    from pathlib import Path
    product = json.loads(Path('/home/exedev/core-data/reports/2026-11-24/auction_0926/auction_panorama.json').read_text())['panorama']
    html, plain = render_auction_panorama(product)
    for label in ('大票吸金', '④ 资金去向雷达', '中际旭创', '新易盛', '大东方', '好当家'):
        assert label in html and label in plain
    assert len(html.encode()) < 100_000


def test_c1569_real_market_metrics():
    import gzip
    import json
    from pathlib import Path
    from engine_core.auction_panorama import build_auction_panorama
    root = Path('/home/exedev/core-data')
    path = next((root / 'auction_stock_facts/trade_date=2026-11-24').rglob('rows.jsonl.gz'))
    with gzip.open(path, 'rt') as stream:
        rows = [json.loads(line) for line in stream]
    result = build_auction_panorama({'trade_date': '2026-11-24', 'asof': '2026-11-24T09:26:00+08:00', 'rows': rows}, plate_members=[], yesterday_pool=[])
    distribution = result['overview']['market_distribution']
    assert distribution['valid_n'] == sum(distribution[k] for k in distribution if k != 'valid_n')
    assert result['overview']['board_style']['main_10cm']['n'] > 0
    assert 0 < result['overview']['concentration']['top10_share'] < 1
    weak = result['capital_flow']['weak_seals']
    assert weak and all(r['seal_to_amount_ratio'] < .5 for r in weak)
    assert [r['seal_to_amount_ratio'] for r in weak] == sorted(r['seal_to_amount_ratio'] for r in weak)


def test_c1569_real_theme_partial_delta():
    import json
    from pathlib import Path
    from engine_core.auction_theme_buckets import build_hot_theme_buckets
    data = json.loads((Path(__file__).parent / 'fixtures/real/c1351/excerpt.json').read_text())
    hot = next(h for h in data['hot'] if h['event_id'] == 'kaipan_hot_092520')
    previous = {r['symbol']: r for r in data['auction_0924']}
    registry = {str(r.get('plate_code') or r.get('code')): r.get('class', r.get('plate_class')) for r in data['registry']['rows']}
    for plate in hot['rows']:
        symbols = [r['symbol'] for r in data['auction_0925'] if r.get('price_milli') is not None and r['symbol'] in previous and any(str(p['plate_code']) == str(plate['plate_code']) for p in data['mapping'].get(r['symbol'], []))]
        if registry.get(str(plate['plate_code'])) in ('THEME', 'NICHE') and len(symbols) >= 10:
            symbols = symbols[:10]
            break
    current = [r for r in data['auction_0925'] if r['symbol'] in symbols]
    prior = [previous[s] for s in symbols[:9]]
    mapping = {s: data['mapping'][s] for s in symbols}
    result = build_hot_theme_buckets(current + prior, mapping, [plate], data['registry']['rows'], plate_baselines={str(plate['plate_code']): 1.0})
    theme = result['themes'][0]
    assert theme['amount_delta_yuan'] == sum(r['amount_yuan'] - previous[r['symbol']]['amount_yuan'] for r in current if r['symbol'] in previous and r['symbol'] in symbols[:9])
    assert theme['amount_delta_coverage'] == .9
    assert theme['crowding_multiple'] == round(theme['amount_yuan'], 2)


def test_c1570_real_distribution_and_plate_filter():
    import gzip
    import json
    from pathlib import Path
    from engine_core.auction_panorama import build_auction_panorama
    root = Path('/home/exedev/core-data')
    product = json.loads((root / 'reports/2026-11-24/auction_0926/auction_panorama.json').read_text())['panorama']
    path = next((root / 'auction_stock_facts/trade_date=2026-11-24').rglob('rows.jsonl.gz'))
    with gzip.open(path, 'rt') as stream:
        rows = [json.loads(line) for line in stream]
    metrics = build_auction_panorama({'trade_date': '2026-11-24', 'asof': '2026-11-24T09:26:00+08:00', 'rows': rows}, plate_members=[], yesterday_pool=[])
    product['overview']['market_distribution'] = metrics['overview']['market_distribution']
    product['capital_flow'] = metrics['capital_flow']
    html, _ = render_auction_panorama(product)
    assert '全市场10档竞价涨跌分布' in html
    assert all(label in html for label in ('≥7%', '5~7%', '3~5%', '0~3%', '平盘', '-3~0%', '-5~-3%', '≤-5%'))
    assert '题材封板:未封' in html
    plate = html.split('① 热点题材竞价分桶', 1)[1].split('② 昨日连板', 1)[0]
    assert '福斯特' not in plate and '步长制药' not in plate
    assert '封成比' in html


def test_c1570_real_ladder_table_and_size():
    import json
    from pathlib import Path
    product = json.loads(Path('/home/exedev/core-data/reports/2026-11-24/auction_0926/auction_panorama.json').read_text())['panorama']
    html, _ = render_auction_panorama(product)
    ladder = html.split('② 昨日连板', 1)[1].split('④ 资金去向', 1)[0]
    assert all(label in ladder for label in ('data-matrix="ladder-2d"', '主线题材', '拟2板(昨1板)', '#fff1f0'))
    assert '封单—' not in ladder
    assert len(html.encode()) < 100_000


def test_c1571_real_matrix_and_merged_themes():
    import json
    from pathlib import Path
    product = json.loads(Path('/home/exedev/core-data/reports/2026-11-24/auction_0926/auction_panorama.json').read_text())['panorama']
    html, _ = render_auction_panorama(product)
    assert 'data-matrix="ladder-2d"' in html
    assert all(x in html for x in ('主线题材', '更高(昨≥4板)', '拟4板(昨3板)', '拟3板(昨2板)', '拟2板(昨1板)', '拟首板'))
    assert '#fff1f0' in html and ('#f6ffed' in html or '#fffbe6' in html)
    assert '已省略' in html and '中位' in html
    assert '① 板块竞价全景' not in html
    assert '① 热点题材竞价分桶' in html
    assert len(html.encode()) < 90_000


def test_c1947_real_theme_microstructure_rendering():
    import json
    from pathlib import Path
    from engine_core.auction_theme_buckets import build_hot_theme_buckets
    from engine_core.auction_panorama_view import _render_theme_buckets_section
    data = json.loads((Path(__file__).parent / 'fixtures/real/c1351/excerpt.json').read_text())
    hot = next(h for h in data['hot'] if h['event_id'] == 'kaipan_hot_092520')
    result = build_hot_theme_buckets(data['auction_0925'] + data['auction_0924'], data['mapping'], hot['rows'], data['registry']['rows'], top_n_hot=243)
    theme = next(t for t in result['themes'] if t['change_delta_24_25_pp'] is not None and abs(t['unmatched_net_yuan'] or 0) >= 1_000_000)
    html, plain = _render_theme_buckets_section({'status': 'available', 'curated_themes': [theme]})
    pulse = f"24→25 {theme['change_delta_24_25_pp']:+.2f}pp"
    u = theme['unmatched_net_yuan']
    magnitude = f'{u / 1e8:+.2f}亿' if abs(u) >= 1e8 else f'{u / 1e4:+.0f}万'
    assert pulse in ''.join(plain)
    assert f"({theme['change_delta_24_25_pp']:+.2f}pp)" in html
    assert f'未匹配 {magnitude}' in html
    assert f'未匹配{magnitude}' in ''.join(plain)
