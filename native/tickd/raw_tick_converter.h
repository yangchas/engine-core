#pragma once

#include <cstdint>
#include <string>

#include "raw_tick.h"

namespace tickd {

// SourceTickRecord mirrors the decoded DataRecord / old stock_data row fields.
// It deliberately avoids protobuf and TDengine headers so conversion can be
// tested without linking live IO libraries.
struct SourceTickRecord {
    int64_t tss = 0;
    double lp = 0.0;
    double o = 0.0;
    double h = 0.0;
    double l = 0.0;
    double lc = 0.0;
    double a = 0.0;
    int64_t v = 0;
    int64_t p = 0;

    double ap[5] = {0.0};
    double bp[5] = {0.0};
    int64_t av[5] = {0};
    int64_t bv[5] = {0};

    std::string symbol;
    std::string exchange;
    std::string market;

    int64_t inst_vol = 0;
    int64_t inst_amt = 0;
    int64_t large_net = 0;
    int64_t main_buy = 0;
    int64_t main_sell = 0;
    int64_t main_net = 0;
    int32_t turn_real_bp = 0;
    int64_t real_mcap_yuan = 0;
    int32_t auc_vr_bp = 0;
    int32_t speed_bp = 0;
    int32_t vol_ratio_bp = 0;
    int32_t zt_board = 0;
    int64_t auction_net_yuan = 0;
    int64_t auc_amt_yuan = 0;
    int64_t kpl_amt_2m_yuan = 0;
    uint32_t kpl_ext_flags = 0;

    double limit_up = 0.0;
    double limit_down = 0.0;
    int16_t limit_band_bp = 0;
    bool no_price_limit = false;
    bool is_st = false;
};

class RawTickConverter {
public:
    static bool from_source_record(const SourceTickRecord& source, RawTick& out);

    static int price_to_milli(double price);
    static int64_t amount_to_yuan(double amount);
    static bool copy_symbol(const std::string& symbol, char (&out)[7]);
    static bool copy_market(const std::string& market, char (&out)[8]);
};

}  // namespace tickd
