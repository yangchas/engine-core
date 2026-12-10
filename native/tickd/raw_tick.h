#pragma once

#include <cstdint>

namespace tickd {

struct RawTick {
    char symbol[7] = {0};
    char market[8] = {0};

    int64_t ts_ms = 0;
    int px_milli = 0;
    int pc_milli = 0;
    int o_milli = 0;
    int h_milli = 0;
    int l_milli = 0;

    int64_t amt_yuan = 0;
    // Shares, not lots. Keep this unit stable across live and replay.
    int64_t vol_units = 0;

    int ap_milli[5] = {0};
    int bp_milli[5] = {0};
    int64_t av[5] = {0};
    int64_t bv[5] = {0};

    int64_t inst_vol = 0;
    int64_t inst_amt_yuan = 0;
    int64_t large_net_yuan = 0;
    int64_t main_buy_yuan = 0;
    int64_t main_sell_yuan = 0;
    int64_t main_net_yuan = 0;
    int32_t turn_real_bp = 0;
    int64_t real_mcap_yuan = 0;
    int32_t auc_vr_bp = 0;
    int32_t kpl_speed_bp = 0;
    int32_t vol_ratio_bp = 0;
    int32_t zt_board = 0;
    int64_t auction_net_yuan = 0;
    int64_t auc_amt_yuan = 0;
    int64_t kpl_amt_2m_yuan = 0;
    uint32_t kpl_ext_flags = 0;

    int limit_up_milli = 0;
    int limit_down_milli = 0;
    // 0 = infer by market/symbol, 500/1000/2000/3000 = explicit limit band,
    // -1 = no price-limit day. Keep primitive fields to avoid per-tick strings.
    int16_t limit_band_bp = 0;
    bool no_price_limit = false;
    bool is_st = false;
};

}  // namespace tickd
