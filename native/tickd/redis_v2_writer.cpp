#include "redis_v2_writer.h"

#include <algorithm>
#include <cstdlib>
#include <ctime>
#include <iomanip>
#include <fstream>
#include <iostream>
#include <map>
#include <regex>
#include <limits>
#include <sstream>
#include <vector>

#include <openssl/sha.h>

#include "auction_calculator.h"
#include "runtime_batch_stats.h"

namespace tickd {

namespace {

constexpr int64_t kMillisPerSecond = 1000;

bool shanghai_tm_from_timestamp_ms(int64_t ts_ms, std::tm& out) {
    if (ts_ms <= 0) {
        return false;
    }
    const std::time_t shanghai_seconds = static_cast<std::time_t>(ts_ms / kMillisPerSecond + 8 * 60 * 60);
#if defined(_WIN32)
    return gmtime_s(&out, &shanghai_seconds) == 0;
#else
    return gmtime_r(&shanghai_seconds, &out) != nullptr;
#endif
}

int shanghai_hms(int64_t ts_ms) {
    std::tm market_tm{};
    if (!shanghai_tm_from_timestamp_ms(ts_ms, market_tm)) {
        return 0;
    }
    return market_tm.tm_hour * 10000 + market_tm.tm_min * 100 + market_tm.tm_sec;
}

// Read the configured Core calendar, requiring explicit coverage for every
// date traversed. Missing, conflicting or malformed entries fail closed.
int64_t full_expiry(const std::string& date) {
    const char* root = std::getenv("CORE_DATA_ROOT");
    if (!root || !*root) return 0;
    std::ifstream in(std::string(root) + "/trade_calendar/calendar.json");
    if (!in) return 0;
    std::ostringstream buffer; buffer << in.rdbuf();
    const std::string text = buffer.str();
    std::smatch match;
    const std::regex lit_from_re(R"re("lit_from"\s*:\s*"([0-9]{4}-[0-9]{2}-[0-9]{2})")re");
    const std::regex lit_to_re(R"re("lit_to"\s*:\s*"([0-9]{4}-[0-9]{2}-[0-9]{2})")re");
    if (!std::regex_search(text, match, lit_from_re)) return 0;
    const std::string first = match[1];
    if (!std::regex_search(text, match, lit_to_re)) return 0;
    const std::string last = match[1];
    if (date < first || date > last) return 0;
    auto array_contents = [&](const char* name) -> std::string {
        const std::string marker = std::string("\"") + name + "\"";
        const auto p = text.find(marker);
        if (p == std::string::npos) return {};
        const auto a = text.find('[', p + marker.size());
        if (a == std::string::npos) return {};
        const auto b = text.find(']', a + 1);
        return b == std::string::npos ? std::string() : text.substr(a + 1, b - a - 1);
    };
    const std::string days_text = array_contents("days");
    if (days_text.empty()) return 0;
    const std::regex object_re(R"re(\{[^{}]*\})re");
    const std::regex date_re(R"re("d"\s*:\s*"([0-9]{4}-[0-9]{2}-[0-9]{2})")re");
    const std::regex trading_re(R"re("t"\s*:\s*([01])(?:\s*[,}]))re");
    std::map<std::string, int> days;
    for (auto it = std::sregex_iterator(days_text.begin(), days_text.end(), object_re); it != std::sregex_iterator(); ++it) {
        const std::string obj = it->str(); std::smatch d, t;
        if (!std::regex_search(obj, d, date_re) || !std::regex_search(obj, t, trading_re) ||
            !days.emplace(d[1], t[1] == "1" ? 1 : 0).second) return 0;
    }
    const std::string conflicts = array_contents("conflicts");
    std::map<std::string, bool> conflict_dates;
    for (auto it = std::sregex_iterator(conflicts.begin(), conflicts.end(), date_re); it != std::sregex_iterator(); ++it)
        conflict_dates[(*it)[1]] = true;
    std::tm tm{};
    std::istringstream date_in(date); date_in >> std::get_time(&tm, "%Y-%m-%d");
    if (date_in.fail()) return 0;
    const std::time_t start = timegm(&tm);
    int found = 0;
    for (int i = 0; i < 370; ++i) {
        const std::time_t current = start + static_cast<std::time_t>(i) * 86400;
        std::tm day{}; if (!gmtime_r(&current, &day)) return 0;
        char formatted[11]; if (std::strftime(formatted, sizeof(formatted), "%Y-%m-%d", &day) != 10) return 0;
        const std::string d(formatted);
        const auto item = days.find(d);
        if (d > last || item == days.end() || conflict_dates.count(d)) return 0;
        if (i == 0 && item->second != 1) return 0;
        if (i > 0 && item->second == 1 && ++found == 5) return static_cast<int64_t>(current) - 8 * 3600;
    }
    return 0;
}

}  // namespace

RedisV2Writer::RedisV2Writer(const ConfigV2& config) : config_(config) {}

bool RedisV2Writer::initialize() {
    initialized_ = true;
    return true;
}

void RedisV2Writer::shutdown() {
    initialized_ = false;
}

bool RedisV2Writer::should_write_q2(const QuoteState& state, int64_t logical_ts_ms) const {
    if (!initialized_ || state.symbol[0] == '\0' || !is_equity_alias_state(state)) {
        return false;
    }
    const bool keepalive_due = config_.processing.q2_keepalive_interval_ms > 0 &&
        state.ts_ms > 0 && state.last_written_ts_ms > 0 &&
        state.ts_ms > state.last_written_ts_ms &&
        logical_ts_ms - state.last_written_ts_ms >= config_.processing.q2_keepalive_interval_ms;
    if (state.dirty_mask == DIRTY_NONE &&
        !(state.auction_fields_reset_pending && state.ts_ms > 0) && !keepalive_due) {
        return false;
    }

    if (keepalive_due) return true;

    const bool has_anchor_dirty = (state.dirty_mask & (DIRTY_A20 | DIRTY_A24 | DIRTY_A25)) != 0;
    if (has_anchor_dirty) {
        return true;
    }

    if (state.last_written_ts_ms <= 0) {
        return true;
    }
    return logical_ts_ms - state.last_written_ts_ms >= config_.processing.q2_min_write_interval_ms;
}

std::string RedisV2Writer::quote_key(const QuoteState& state) const {
    return config_.redis.q2_prefix + std::string(state.symbol);
}

std::string RedisV2Writer::active_symbol_key(int64_t logical_ts_ms) const {
    const std::string date = trade_date_yyyymmdd(logical_ts_ms);
    if (date.empty()) {
        return "";
    }
    return config_.redis.q2_prefix + "active:" + date;
}

RedisFieldList RedisV2Writer::build_q2_fields(const QuoteState& state) const {
    RedisFieldList fields;
    fields.reserve(26);
    fields.emplace_back("px", to_string_i32(state.px_milli));
    fields.emplace_back("pc", to_string_i32(state.pc_milli));
    fields.emplace_back("amt", to_string_i64(state.amt_yuan));
    fields.emplace_back("vol", to_string_i64(state.vol_units));
    fields.emplace_back("iv", to_string_i64(state.inst_vol));
    fields.emplace_back("ia", to_string_i64(state.inst_amt_yuan));
    fields.emplace_back("ln", to_string_i64(state.large_net_yuan));
    fields.emplace_back("ts", to_string_i64(state.ts_ms));
    fields.emplace_back("ph", to_string_i32(static_cast<int>(state.phase)));
    fields.emplace_back("ls", to_string_i32(static_cast<int>(state.limit_state)));
    fields.emplace_back("mx", to_string_i32(state.mx_milli));
    fields.emplace_back("mn", to_string_i32(state.mn_milli));
    fields.emplace_back("spd1m", to_string_i32(state.spd1m_bp));
    fields.emplace_back("amt2m", to_string_i64(state.amt2m_yuan));
    fields.emplace_back("amt5m", to_string_i64(state.amt5m_yuan));
    fields.emplace_back("vec3m", to_string_i32(state.vec3m_bp));
    fields.emplace_back("vec5m", to_string_i32(state.vec5m_bp));
    const bool has_auction_state =
        state.auction_fields_reset_pending ||
        state.phase == MarketPhase::Auction ||
        state.auction.a20_px_milli > 0 ||
        state.auction.a24_px_milli > 0 ||
        state.auction.a25_px_milli > 0 ||
        state.auction.match_amt_yuan > 0 ||
        state.auction.rest_bid_amt_yuan > 0 ||
        state.auction.rest_ask_amt_yuan > 0;
    if (has_auction_state) {
        fields.emplace_back("a20", to_string_i32(state.auction.a20_px_milli));
        fields.emplace_back("a24", to_string_i32(state.auction.a24_px_milli));
        fields.emplace_back("a25", to_string_i32(state.auction.a25_px_milli));
        fields.emplace_back("am", to_string_i64(state.auction.match_amt_yuan));
        fields.emplace_back("br", to_string_i64(state.auction.rest_bid_amt_yuan));
        fields.emplace_back("ar", to_string_i64(state.auction.rest_ask_amt_yuan));
    }
    fields.emplace_back("mk", std::string(state.market));
    fields.emplace_back("b1a", to_string_i64(state.bid1_amt_yuan));
    fields.emplace_back("a1a", to_string_i64(state.ask1_amt_yuan));
    if (state.kpl_ext_flags != 0) {
        fields.emplace_back("mbuy", std::to_string(state.main_buy_yuan));
        fields.emplace_back("msell", std::to_string(state.main_sell_yuan));
        fields.emplace_back("mnet", std::to_string(state.main_net_yuan));
        fields.emplace_back("tr", std::to_string(state.turn_real_bp));
        fields.emplace_back("rmc", std::to_string(state.real_mcap_yuan));
        fields.emplace_back("avr", std::to_string(state.auc_vr_bp));
        fields.emplace_back("kspd", std::to_string(state.kpl_speed_bp));
        fields.emplace_back("vr", std::to_string(state.vol_ratio_bp));
        fields.emplace_back("ztb", std::to_string(state.zt_board));
        fields.emplace_back("kflg", std::to_string(state.kpl_ext_flags));
        fields.emplace_back("amnet", std::to_string(state.auction_net_yuan));
        fields.emplace_back("aamt", std::to_string(state.auc_amt_yuan));
        fields.emplace_back("kamt2m", std::to_string(state.kpl_amt_2m_yuan));
    }
    return fields;
}

void RedisV2Writer::mark_q2_written(QuoteState& state, int64_t logical_ts_ms) const {
    state.last_written_px_milli = state.px_milli;
    state.last_written_amt_yuan = state.amt_yuan;
    state.last_written_ts_ms = logical_ts_ms;
    state.dirty_mask = DIRTY_NONE;
}

int RedisV2Writer::commit_q2_writes(QuoteStateStore& store, int64_t logical_ts_ms) const {
    int committed = 0;
    store.for_each_active([&](QuoteState& state) {
        if (!should_write_q2(state, logical_ts_ms)) {
            return;
        }
        mark_q2_written(state, logical_ts_ms);
        state.auction_fields_reset_pending = false;
        ++committed;
    });
    return committed;
}

std::vector<RedisCommand> RedisV2Writer::build_q2_commands(const QuoteStateStore& store, int64_t logical_ts_ms) const {
    std::vector<RedisCommand> commands;
    commands.reserve(store.size() * 2 + 2);
    std::vector<std::string> active_symbols;
    active_symbols.reserve(std::min<std::size_t>(store.size(), 512));
    store.for_each_active([&](const QuoteState& state) {
        if (!should_write_q2(state, logical_ts_ms)) {
            return;
        }

        std::string key = quote_key(state);
        RedisCommand hset;
        hset.type = RedisCommandType::HSetMulti;
        hset.key = key;
        hset.fields = build_q2_fields(state);
        commands.emplace_back(std::move(hset));

        RedisCommand expire;
        expire.type = RedisCommandType::Expire;
        expire.key = std::move(key);
        expire.ttl_seconds = config_.redis.quote_ttl_seconds;
        commands.emplace_back(std::move(expire));

        active_symbols.emplace_back(state.symbol);
    });

    const std::string active_key = active_symbol_key(logical_ts_ms);
    if (!active_symbols.empty() && !active_key.empty()) {
        RedisCommand active_sadd;
        active_sadd.type = RedisCommandType::SAdd;
        active_sadd.key = active_key;
        active_sadd.members = std::move(active_symbols);
        commands.emplace_back(std::move(active_sadd));

        RedisCommand active_expire;
        active_expire.type = RedisCommandType::Expire;
        active_expire.key = active_key;
        active_expire.ttl_seconds = config_.redis.quote_ttl_seconds;
        commands.emplace_back(std::move(active_expire));
    }
    return commands;
}

std::vector<RedisCommand> RedisV2Writer::build_a2_commands(
    const QuoteStateStore& store,
    const SnapshotTriggerState& trigger,
    int64_t logical_ts_ms
) const {
    std::vector<RedisCommand> commands;
    const std::string tag = auction_tag_from_trigger(trigger);
    if (!initialized_ || tag.empty() || logical_ts_ms <= 0) {
        return commands;
    }

    std::vector<const QuoteState*> candidates;
    candidates.reserve(store.size());
    store.for_each_active([&](const QuoteState& state) {
        if (state.symbol[0] == '\0' || state.auction.ts_ms <= 0) {
            return;
        }
        if (state.auction.match_amt_yuan <= 0 &&
            state.auction.rest_bid_amt_yuan <= 0 &&
            state.auction.rest_ask_amt_yuan <= 0) {
            return;
        }
        candidates.push_back(&state);
    });

    const std::size_t top_n = static_cast<std::size_t>(std::max(1, config_.redis.auction_top_n));
    auto top_by = [&](auto score_fn) {
        std::vector<const QuoteState*> rows = candidates;
        const std::size_t keep = std::min(top_n, rows.size());
        if (rows.size() > keep) {
            std::partial_sort(rows.begin(), rows.begin() + keep, rows.end(), [&](const QuoteState* lhs, const QuoteState* rhs) {
                return score_fn(*lhs) > score_fn(*rhs);
            });
            rows.resize(keep);
        } else {
            std::sort(rows.begin(), rows.end(), [&](const QuoteState* lhs, const QuoteState* rhs) {
                return score_fn(*lhs) > score_fn(*rhs);
            });
        }
        return rows;
    };

    const std::vector<const QuoteState*> top_amount_rows = top_by([](const QuoteState& state) {
        return state.auction.match_amt_yuan;
    });

    RedisFieldList fields;
    fields.reserve(4);
    fields.emplace_back("meta", build_a2_meta_json(tag, logical_ts_ms, static_cast<int>(candidates.size())));
    fields.emplace_back("top_amt", build_top_json(top_amount_rows, tag));
    fields.emplace_back("top_br", build_top_json(top_by([](const QuoteState& state) {
        return state.auction.rest_bid_amt_yuan;
    }), tag));
    fields.emplace_back("top_chg", build_top_json(top_by([&](const QuoteState& state) {
        const AuctionChangeFact fact = auction_change_fact(
            state,
            auction_snapshot_price_fact(state, tag)
        );
        return fact.available
            ? static_cast<int64_t>(fact.change_bp)
            : std::numeric_limits<int64_t>::min();
    }), tag));

    const std::string key = config_.redis.a2_prefix + trade_date_yyyymmdd(logical_ts_ms) + ":" + tag;
    RedisCommand hset;
    hset.type = RedisCommandType::HSetMulti;
    hset.key = key;
    hset.fields = std::move(fields);
    commands.emplace_back(std::move(hset));

    RedisCommand expire;
    expire.type = RedisCommandType::Expire;
    expire.key = key;
    expire.ttl_seconds = config_.redis.auction_ttl_seconds;
    commands.emplace_back(std::move(expire));

    const std::string date = trade_date_yyyymmdd(logical_ts_ms);
    const std::string legacy_key = config_.redis.legacy_auction_prefix + date + ":" + tag;
    RedisCommand legacy_hset;
    legacy_hset.type = RedisCommandType::HSetMulti;
    legacy_hset.key = legacy_key;
    legacy_hset.fields.reserve(3);
    legacy_hset.fields.emplace_back("summary", build_legacy_summary_json(tag, logical_ts_ms, candidates));
    legacy_hset.fields.emplace_back("top_amount", build_legacy_top_amount_json(top_amount_rows, tag));
    legacy_hset.fields.emplace_back("meta", build_a2_meta_json(tag, logical_ts_ms, static_cast<int>(candidates.size())));
    commands.emplace_back(std::move(legacy_hset));

    RedisCommand legacy_expire;
    legacy_expire.type = RedisCommandType::Expire;
    legacy_expire.key = legacy_key;
    legacy_expire.ttl_seconds = config_.redis.auction_ttl_seconds;
    commands.emplace_back(std::move(legacy_expire));

    if (tag == "0920" || tag == "0924" || tag == "0925") {
        const std::string latest_key = config_.redis.legacy_auction_prefix + date + ":latest";
        RedisCommand latest_hset;
        latest_hset.type = RedisCommandType::HSetMulti;
        latest_hset.key = latest_key;
        latest_hset.fields.emplace_back("tag", tag);
        latest_hset.fields.emplace_back("ts", to_string_i64(logical_ts_ms));
        commands.emplace_back(std::move(latest_hset));

        RedisCommand latest_expire;
        latest_expire.type = RedisCommandType::Expire;
        latest_expire.key = latest_key;
        latest_expire.ttl_seconds = config_.redis.auction_ttl_seconds;
        commands.emplace_back(std::move(latest_expire));
    }
    if (tag == "0925") {
        const std::string anchor_key = config_.redis.legacy_anchor_prefix + date;
        RedisCommand anchor_set;
        anchor_set.type = RedisCommandType::SetString;
        anchor_set.key = anchor_key;
        anchor_set.value = build_anchor_archive_json(tag, candidates);
        commands.emplace_back(std::move(anchor_set));

        RedisCommand anchor_expire;
        anchor_expire.type = RedisCommandType::Expire;
        anchor_expire.key = anchor_key;
        anchor_expire.ttl_seconds = 3 * 24 * 60 * 60;
        commands.emplace_back(std::move(anchor_expire));
    }
    if (tag == "0920" || tag == "0924" || tag == "0925") {
        const std::string iso_date = trade_date_iso8601(logical_ts_ms);
        const int64_t expires = full_expiry(iso_date);
        if (expires <= logical_ts_ms / 1000) {
            std::cerr << "C977 full auction calendar missing or insufficient for " << iso_date << '\n';
        } else {
            const int idx = tag == "0920" ? 0 : tag == "0924" ? 1 : 2;
            std::vector<const QuoteState*> full;
            store.for_each_active([&](const QuoteState& state) {
                const AuctionFullCutoff& snap = state.auction.full_cutoffs[idx];
                const std::string symbol(state.symbol);
                if (symbol.size() != 6 || !std::all_of(symbol.begin(), symbol.end(), [](char c) { return c >= '0' && c <= '9'; })) return;
                if (snap.ts_ms > 0 && (snap.match_amt_yuan > 0 || snap.rest_bid_amt_yuan > 0 || snap.rest_ask_amt_yuan > 0)) full.push_back(&state);
            });
            std::sort(full.begin(), full.end(), [idx](const QuoteState* a, const QuoteState* b) {
                const auto x = a->auction.full_cutoffs[idx].match_amt_yuan;
                const auto y = b->auction.full_cutoffs[idx].match_amt_yuan;
                return x != y ? x > y : std::string(a->symbol) < std::string(b->symbol);
            });
            std::ostringstream json; json << '{';
            for (std::size_t i = 0; i < full.size(); ++i) {
                const AuctionFullCutoff& snap = full[i]->auction.full_cutoffs[idx];
                const bool matched = snap.match_px_milli > 0;
                const bool available = matched || snap.fallback_ts_ms > 0;
                const int price = matched ? snap.match_px_milli : snap.fallback_px_milli;
                const int pc = matched ? snap.match_pc_milli : available ? snap.fallback_pc_milli : snap.latest_pc_milli;
                if (i) json << ',';
                json << '"' << full[i]->symbol << "\":{\"price_milli\":";
                if (available) json << price; else json << "null";
                json << ",\"pre_close_milli\":"; if (pc > 0) json << pc; else json << "null";
                json << ",\"change_bp\":";
                if (available && pc > 0) json << (static_cast<int64_t>(price) - pc) * 10000 / pc; else json << "null";
                json << ",\"amount_yuan\":" << snap.match_amt_yuan
                     << ",\"bid_amount_yuan\":" << snap.rest_bid_amt_yuan
                     << ",\"rank_amount\":" << i + 1
                     << ",\"src\":\"" << (matched ? "auction_match" : available ? "indicative_bid_ask_mid" : "missing") << "\""
                     << ",\"ask_amount_yuan\":" << snap.rest_ask_amt_yuan
                     << ",\"tick_ts_ms\":" << snap.ts_ms;
                if (snap.kpl_ext_flags & (1u << 6)) json << ",\"auction_net_yuan\":" << snap.auction_net_yuan;
                if (snap.kpl_ext_flags & (1u << 0)) json << ",\"main_net_yuan\":" << snap.main_net_yuan;
                json << "}";
            }
            json << '}';
            RedisCommand command;
            command.type = RedisCommandType::SetString;
            command.key = config_.redis.core_auction_full_prefix + iso_date + ":" + tag;
            command.secondary_key = command.key + ":meta";
            command.value = json.str();
            command.expire_at = expires;
            command.fields.emplace_back("rows", std::to_string(full.size()));
            command.fields.emplace_back("sha256", sha256_hex(command.value));
            commands.push_back(std::move(command));
        }
    }
    return commands;
}

std::vector<RedisCommand> RedisV2Writer::build_opening_cutoff_commands(
    const QuoteStateStore& store,
    const SnapshotTriggerState& trigger,
    int64_t logical_ts_ms
) const {
    std::vector<RedisCommand> commands;
    if (!initialized_ || !trigger.emit_opening_cutoff || logical_ts_ms <= 0) {
        return commands;
    }

    const int64_t cutoff_ts_ms = opening_cutoff_timestamp_ms(logical_ts_ms);
    const std::string date = trade_date_yyyymmdd(cutoff_ts_ms);
    if (cutoff_ts_ms <= 0 || date.empty()) {
        return commands;
    }

    int row_count = 0;
    int limit_state_valid_count = 0;
    int invalid_row_count = 0;
    const std::string payload = build_opening_cutoff_payload(
        store,
        cutoff_ts_ms,
        &row_count,
        &limit_state_valid_count,
        &invalid_row_count
    );
    const std::string prefix = config_.redis.opening_cutoff_prefix + date + ":0932";
    const std::string payload_key = prefix + ":payload";
    const std::string meta_key = prefix + ":meta";

    RedisFieldList meta;
    meta.emplace_back("published", "1");
    meta.emplace_back("trade_date", date);
    meta.emplace_back("cutoff_ts_ms", std::to_string(cutoff_ts_ms));
    meta.emplace_back("contract_version", "opening_cutoff_v1");
    meta.emplace_back("payload_sha256", sha256_hex(payload));
    meta.emplace_back("row_count", std::to_string(row_count));
    meta.emplace_back("accepted_row_count", std::to_string(row_count - invalid_row_count));
    meta.emplace_back("missing_row_count", "0");
    meta.emplace_back("invalid_row_count", std::to_string(invalid_row_count));
    meta.emplace_back("limit_state_present_count", std::to_string(row_count));
    meta.emplace_back("limit_state_valid_count", std::to_string(limit_state_valid_count));
    meta.emplace_back("limit_state_invalid_count", std::to_string(row_count - limit_state_valid_count));
    meta.emplace_back("snapshot_integrity_status", invalid_row_count == 0 ? "available" : "unavailable");
    meta.emplace_back("universe_source", "quote_state_store");
    meta.emplace_back("universe_trade_date", date);
    meta.emplace_back("universe_asof_ts", "");
    meta.emplace_back("universe_authority_status", "partial");
    meta.emplace_back("universe_unavailable_code", "quote_state_store_universe_unproven");

    // The executor formats this as one Redis EVAL.  Both keys are checked for
    // existence before either is written, making the publication atomic and
    // immutable across retries/restarts.
    RedisCommand atomic_publish;
    atomic_publish.type = RedisCommandType::AtomicCutoffPublish;
    atomic_publish.key = payload_key;
    atomic_publish.secondary_key = meta_key;
    atomic_publish.value = payload;
    atomic_publish.fields = std::move(meta);
    atomic_publish.ttl_seconds = config_.redis.quote_ttl_seconds;
    commands.emplace_back(std::move(atomic_publish));
    return commands;
}

std::vector<RedisCommand> RedisV2Writer::build_runtime_commands(
    const QuoteStateStore& store,
    const RuntimeBatchStats& stats,
    RuntimeMode mode
) const {
    std::vector<RedisCommand> commands;
    if (!initialized_ || stats.logical_ts_ms <= 0) {
        return commands;
    }
    const std::string date = trade_date_yyyymmdd(stats.logical_ts_ms);
    if (date.empty()) {
        return commands;
    }

    RedisFieldList fields;
    fields.reserve(16);
    fields.emplace_back("ts", to_string_i64(stats.logical_ts_ms));
    fields.emplace_back("seq", to_string_i32(static_cast<int>(stats.seq_no)));
    fields.emplace_back("mode", mode == RuntimeMode::Replay ? "replay" : "live");
    fields.emplace_back("source_ts", to_string_i64(stats.source_max_tick_ts_ms));
    fields.emplace_back("wall_ts", to_string_i64(stats.wall_ts_ms));
    fields.emplace_back("delay_ms", to_string_i64(stats.source_delay_ms));
    fields.emplace_back("source_in", to_string_i32(static_cast<int>(stats.source_input)));
    fields.emplace_back("source_ok", to_string_i32(static_cast<int>(stats.source_accepted)));
    fields.emplace_back("source_rej", to_string_i32(static_cast<int>(stats.source_rejected)));
    fields.emplace_back("ticks", to_string_i32(static_cast<int>(stats.engine_ticks)));
    fields.emplace_back("new", to_string_i32(static_cast<int>(stats.new_symbols)));
    fields.emplace_back("redis_cmd", to_string_i32(static_cast<int>(stats.redis_commands)));
    fields.emplace_back("redis_fields", to_string_i32(static_cast<int>(stats.redis_fields)));
    fields.emplace_back("redis_argv", to_string_i32(static_cast<int>(stats.redis_argv)));
    fields.emplace_back("redis_bytes", to_string_i32(static_cast<int>(stats.redis_payload_bytes)));

    const std::string key = config_.redis.m2_prefix + "runtime:" + date;
    RedisCommand hset;
    hset.type = RedisCommandType::HSetMulti;
    hset.key = key;
    hset.fields = std::move(fields);
    commands.emplace_back(std::move(hset));

    RedisCommand expire;
    expire.type = RedisCommandType::Expire;
    expire.key = key;
    expire.ttl_seconds = config_.redis.quote_ttl_seconds;
    commands.emplace_back(std::move(expire));

    std::string trade_date_iso;
    const std::string open_2m_summary_json = build_open_2m_summary_json(
        store,
        stats.logical_ts_ms,
        &trade_date_iso
    );
    if (!open_2m_summary_json.empty() && !trade_date_iso.empty()) {
        RedisCommand open_2m_set;
        open_2m_set.type = RedisCommandType::SetString;
        open_2m_set.key = config_.redis.open2m_summary_prefix + trade_date_iso;
        open_2m_set.value = open_2m_summary_json;
        commands.emplace_back(std::move(open_2m_set));

        RedisCommand open_2m_expire;
        open_2m_expire.type = RedisCommandType::Expire;
        open_2m_expire.key = config_.redis.open2m_summary_prefix + trade_date_iso;
        open_2m_expire.ttl_seconds = config_.redis.quote_ttl_seconds;
        commands.emplace_back(std::move(open_2m_expire));
    }
    return commands;
}

std::string RedisV2Writer::to_string_i64(int64_t value) {
    return std::to_string(value);
}

std::string RedisV2Writer::to_string_i32(int value) {
    return std::to_string(value);
}

std::string RedisV2Writer::trade_date_yyyymmdd(int64_t ts_ms) {
    if (ts_ms <= 0) {
        return "";
    }
    std::tm local_tm{};
    if (!shanghai_tm_from_timestamp_ms(ts_ms, local_tm)) {
        return "";
    }
    char buffer[9] = {0};
    std::strftime(buffer, sizeof(buffer), "%Y%m%d", &local_tm);
    return std::string(buffer);
}

std::string RedisV2Writer::trade_date_iso8601(int64_t ts_ms) {
    if (ts_ms <= 0) {
        return "";
    }
    std::tm local_tm{};
    if (!shanghai_tm_from_timestamp_ms(ts_ms, local_tm)) {
        return "";
    }
    char buffer[11] = {0};
    std::strftime(buffer, sizeof(buffer), "%Y-%m-%d", &local_tm);
    return std::string(buffer);
}

std::string RedisV2Writer::auction_tag_from_trigger(const SnapshotTriggerState& trigger) {
    if (trigger.emit_a25) {
        return "0925";
    }
    if (trigger.emit_a24) {
        return "0924";
    }
    if (trigger.emit_a20) {
        return "0920";
    }
    if (trigger.emit_latest_auction) {
        return "latest";
    }
    return "";
}

std::string RedisV2Writer::build_open_2m_summary_json(
    const QuoteStateStore& store,
    int64_t logical_ts_ms,
    std::string* trade_date_iso
) const {
    if (trade_date_iso != nullptr) {
        *trade_date_iso = trade_date_iso8601(logical_ts_ms);
    }
    if (!initialized_ || logical_ts_ms <= 0) {
        return "";
    }

    std::vector<int64_t> top_amounts;
    top_amounts.reserve(20);
    store.for_each_active([&](const QuoteState& state) {
        if (!is_equity_alias_state(state)) {
            return;
        }
        if (state.phase == MarketPhase::Auction) {
            return;
        }
        if (state.ts_ms <= 0 || state.amt2m_yuan <= 0) {
            return;
        }

        const int64_t amount = state.amt2m_yuan;
        if (top_amounts.size() < 20) {
            top_amounts.emplace_back(amount);
            if (top_amounts.size() == 20) {
                std::sort(top_amounts.begin(), top_amounts.end(), std::greater<int64_t>());
            }
            return;
        }

        if (amount <= top_amounts.back()) {
            return;
        }
        top_amounts.back() = amount;
        for (std::size_t i = top_amounts.size() - 1; i > 0; --i) {
            if (top_amounts[i] <= top_amounts[i - 1]) {
                break;
            }
            std::swap(top_amounts[i], top_amounts[i - 1]);
        }
    });

    if (top_amounts.empty()) {
        return "";
    }

    if (top_amounts.size() < 20) {
        std::sort(top_amounts.begin(), top_amounts.end(), std::greater<int64_t>());
    }

    int64_t top10_amount = 0;
    int64_t top20_amount = 0;
    const std::size_t top10_count = std::min<std::size_t>(10, top_amounts.size());
    const std::size_t top20_count = top_amounts.size();
    for (std::size_t i = 0; i < top_amounts.size(); ++i) {
        top20_amount += top_amounts[i];
        if (i < top10_count) {
            top10_amount += top_amounts[i];
        }
    }

    std::ostringstream out;
    out << "{"
        << "\"trade_date\":\"" << trade_date_iso8601(logical_ts_ms) << "\","
        << "\"top10_amount\":" << top10_amount << ","
        << "\"top20_amount\":" << top20_amount << ","
        << "\"top10_count\":" << top10_count << ","
        << "\"top20_count\":" << top20_count << ","
        << "\"updated_at_ts\":" << logical_ts_ms / 1000
        << "}";
    return out.str();
}

bool RedisV2Writer::is_equity_alias_state(const QuoteState& state) {
    const std::string market(state.market);
    const char* symbol = state.symbol;
    if (!symbol || symbol[0] == '\0') {
        return false;
    }
    if (market == "sz") {
        return (symbol[0] == '0' || symbol[0] == '3') &&
               !(symbol[0] == '3' && symbol[1] == '9');
    }
    if (market == "kc") {
        return symbol[0] == '6' && symbol[1] == '8';
    }
    if (market == "sh") {
        return symbol[0] == '6';
    }
    if (market == "bj" || market == "bs" || market == "nq") {
        return symbol[0] == '8' || symbol[0] == '4';
    }
    return market.empty();
}

std::string RedisV2Writer::change_pct_string(const QuoteState& state, const std::string& tag) {
    const AuctionChangeFact fact = auction_change_fact(
        state,
        auction_snapshot_price_fact(state, tag)
    );
    if (!fact.available) {
        return "null";
    }
    std::ostringstream oss;
    oss.setf(std::ios::fixed);
    oss.precision(6);
    oss << (static_cast<double>(fact.change_bp) / 10000.0);
    return oss.str();
}

std::string RedisV2Writer::build_a2_meta_json(const std::string& tag, int64_t logical_ts_ms, int row_count) const {
    std::ostringstream oss;
    oss << "{\"tag\":\"" << tag << "\",\"ts\":" << logical_ts_ms
        << ",\"n\":" << row_count << "}";
    return oss.str();
}

std::string RedisV2Writer::build_top_json(
    const std::vector<const QuoteState*>& rows,
    const std::string& tag
) const {
    std::ostringstream oss;
    oss << "[";
    for (std::size_t i = 0; i < rows.size(); ++i) {
        const QuoteState& state = *rows[i];
        if (i > 0) {
            oss << ",";
        }
        const AuctionSnapshotPriceFact price_fact = auction_snapshot_price_fact(state, tag);
        const AuctionChangeFact change_fact = auction_change_fact(state, price_fact);
        oss << "{\"s\":\"" << state.symbol << "\",";
        if (price_fact.available) {
            oss << "\"px\":" << price_fact.price_milli << ",";
        } else {
            oss << "\"px\":null,";
        }
        if (change_fact.available) {
            oss << "\"chg\":" << change_fact.change_bp << ",";
        } else {
            oss << "\"chg\":null,";
        }
        oss
            << "\"am\":" << state.auction.match_amt_yuan << ","
            << "\"br\":" << state.auction.rest_bid_amt_yuan << ","
            << "\"ar\":" << state.auction.rest_ask_amt_yuan << ","
            << "\"ls\":" << static_cast<int>(state.limit_state);
        if (state.kpl_ext_flags & (1u << 6)) oss << ",\"an\":" << state.auction_net_yuan;
        if (state.kpl_ext_flags & (1u << 0)) oss << ",\"mn\":" << state.main_net_yuan;
        oss << "}";
    }
    oss << "]";
    return oss.str();
}

std::string RedisV2Writer::build_legacy_summary_json(
    const std::string& tag,
    int64_t logical_ts_ms,
    const std::vector<const QuoteState*>& rows
) const {
    int high_open = 0;
    int low_open = 0;
    int flat_open = 0;
    int valid_stock_count = 0;
    int unavailable_stock_count = 0;
    int limit_up = 0;
    int limit_down = 0;
    int64_t total_match = 0;
    int64_t total_limit_up_bid = 0;
    for (const QuoteState* row : rows) {
        if (!row) {
            continue;
        }
        const AuctionSnapshotPriceFact price_fact = auction_snapshot_price_fact(*row, tag);
        if (price_fact.available) {
            ++valid_stock_count;
        } else {
            ++unavailable_stock_count;
        }
        const AuctionChangeFact change_fact = auction_change_fact(*row, price_fact);
        if (!change_fact.available) {
            // A missing previous close means breadth is unavailable; it is
            // not a factual flat observation.
        } else if (change_fact.change_bp > 0) {
            ++high_open;
        } else if (change_fact.change_bp < 0) {
            ++low_open;
        } else {
            ++flat_open;
        }
        if (row->limit_state == LimitState::Up) {
            ++limit_up;
            total_limit_up_bid += row->auction.rest_bid_amt_yuan;
        } else if (row->limit_state == LimitState::Down) {
            ++limit_down;
        }
        total_match += row->auction.match_amt_yuan;
    }

    std::ostringstream oss;
    oss << "{\"ts\":" << logical_ts_ms
        << ",\"tag\":\"" << tag << "\""
        << ",\"total_stocks\":" << rows.size()
        << ",\"valid_stock_count\":" << valid_stock_count
        << ",\"unavailable_stock_count\":" << unavailable_stock_count
        << ",\"high_open_count\":" << high_open
        << ",\"low_open_count\":" << low_open
        << ",\"flat_open_count\":" << flat_open
        << ",\"limit_up_count\":" << limit_up
        << ",\"limit_down_count\":" << limit_down
        << ",\"total_auction_amount_yuan\":" << total_match
        << ",\"total_limit_up_bid_amount_yuan\":" << total_limit_up_bid
        << "}";
    return oss.str();
}

std::string RedisV2Writer::build_legacy_top_amount_json(
    const std::vector<const QuoteState*>& rows,
    const std::string& tag
) const {
    std::ostringstream oss;
    oss << "[";
    for (std::size_t i = 0; i < rows.size(); ++i) {
        const QuoteState& state = *rows[i];
        if (i > 0) {
            oss << ",";
        }
        const AuctionSnapshotPriceFact price_fact = auction_snapshot_price_fact(state, tag);
        oss << "{\"symbol\":\"" << state.symbol << "\""
            << ",\"price\":";
        if (price_fact.available) {
            oss << (price_fact.price_milli / 1000.0);
        } else {
            oss << "null";
        }
        oss << ",\"change_pct\":" << change_pct_string(state, tag)
            << ",\"auction_amount_yuan\":" << state.auction.match_amt_yuan
            << ",\"bid_amount_yuan\":" << state.auction.rest_bid_amt_yuan
            << "}";
    }
    oss << "]";
    return oss.str();
}

std::string RedisV2Writer::build_anchor_archive_json(
    const std::string& tag,
    const std::vector<const QuoteState*>& rows
) const {
    std::ostringstream oss;
    oss << "{";
    for (std::size_t i = 0; i < rows.size(); ++i) {
        const QuoteState& state = *rows[i];
        if (i > 0) {
            oss << ",";
        }
        oss << "\"" << state.symbol << "\":{"
            << "\"change_pct\":" << change_pct_string(state, tag)
            << ",\"amount\":" << state.auction.match_amt_yuan
            << ",\"bid_amount\":" << state.auction.rest_bid_amt_yuan
            << ",\"tag\":\"" << tag << "\""
            << ",\"source\":\"redis_0925\"";
        const AuctionState& auction = state.auction;
        if (auction.a25_match_px_milli > 0) {
            oss << ",\"a25_src\":\"auction_match\",\"a25_fb_ts\":null";
        } else if (auction.a25_fb_ts_ms > 0) {
            oss << ",\"a25_src\":\"indicative_bid_ask_mid\",\"a25_fb_ts\":" << auction.a25_fb_ts_ms;
        } else {
            oss << ",\"a25_src\":\"missing\",\"a25_fb_ts\":null";
        }
        const bool matched = auction.a25_match_px_milli > 0;
        const bool available = matched || auction.a25_fb_ts_ms > 0;
        const int selected_px = matched ? auction.a25_match_px_milli : auction.a25_fb_milli;
        const int64_t selected_ts = matched ? auction.a25_match_ts_ms : auction.a25_fb_ts_ms;
        const int selected_pc = matched ? auction.a25_match_pc_milli : auction.a25_fb_pc_milli;
        if (available) {
            oss << ",\"a25_px\":" << selected_px << ",\"a25_ts\":" << selected_ts;
            if (selected_pc > 0) {
                oss << ",\"a25_pc\":" << selected_pc
                    << ",\"a25_change_bp\":" << (static_cast<int64_t>(selected_px) - selected_pc) * 10000 / selected_pc;
            } else {
                oss << ",\"a25_pc\":null,\"a25_change_bp\":null";
            }
        } else {
            oss << ",\"a25_px\":null,\"a25_ts\":null,\"a25_pc\":null,\"a25_change_bp\":null";
        }
        oss << "}";
    }
    oss << "}";
    return oss.str();
}

std::string RedisV2Writer::build_opening_cutoff_payload(
    const QuoteStateStore& store,
    int64_t logical_ts_ms,
    int* row_count,
    int* limit_state_valid_count,
    int* invalid_row_count
) const {
    std::vector<const QuoteState*> rows;
    const std::string cutoff_date = trade_date_yyyymmdd(logical_ts_ms);
    store.for_each_active([&](const QuoteState& state) {
        if (state.symbol[0] == '\0' || state.ts_ms <= 0 || state.ts_ms > logical_ts_ms ||
            shanghai_hms(state.ts_ms) < 93000 || trade_date_yyyymmdd(state.ts_ms) != cutoff_date ||
            !is_equity_alias_state(state)) {
            return;
        }
        rows.push_back(&state);
    });
    std::sort(rows.begin(), rows.end(), [](const QuoteState* lhs, const QuoteState* rhs) {
        return std::string(lhs->symbol) < std::string(rhs->symbol);
    });
    if (row_count != nullptr) {
        *row_count = static_cast<int>(rows.size());
    }
    int valid_limit_states = 0;
    int invalid_rows = 0;
    std::ostringstream payload;
    payload << "{\"rows\":[";
    for (std::size_t i = 0; i < rows.size(); ++i) {
        const QuoteState& state = *rows[i];
        if (i > 0) {
            payload << ",";
        }
        const int limit_state = static_cast<int>(state.limit_state);
        if (limit_state >= -1 && limit_state <= 1) {
            ++valid_limit_states;
        }
        if (state.ts_ms <= 0 || state.px_milli <= 0 || state.pc_milli <= 0 ||
            state.amt2m_yuan < 0 || limit_state < -1 || limit_state > 1) {
            ++invalid_rows;
        }
        payload << "{\"symbol\":\"" << state.symbol
                << "\",\"source_ts_ms\":" << state.ts_ms
                << ",\"px_milli\":" << state.px_milli
                << ",\"pc_milli\":" << state.pc_milli
                << ",\"amount_2m_yuan\":" << state.amt2m_yuan
                << ",\"limit_state\":" << limit_state
                << "}";
    }
    payload << "]}";
    if (limit_state_valid_count != nullptr) {
        *limit_state_valid_count = valid_limit_states;
    }
    if (invalid_row_count != nullptr) {
        *invalid_row_count = invalid_rows;
    }
    return payload.str();
}

std::string RedisV2Writer::sha256_hex(const std::string& value) {
    unsigned char digest[SHA256_DIGEST_LENGTH] = {0};
    SHA256(
        reinterpret_cast<const unsigned char*>(value.data()),
        value.size(),
        digest
    );
    std::ostringstream out;
    out << std::hex << std::setfill('0');
    for (unsigned char byte : digest) {
        out << std::setw(2) << static_cast<int>(byte);
    }
    return out.str();
}

}  // namespace tickd
