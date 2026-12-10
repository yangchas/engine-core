#pragma once

#include <cstdint>

#include "auction_state.h"
#include "dirty_mask.h"
#include "minute_ring.h"
#include "runtime_mode.h"

namespace tickd {

struct QuoteState {
    char symbol[7] = {0};
    char market[8] = {0};

    int64_t ts_ms = 0;
    MarketPhase phase = MarketPhase::Premarket;
    LimitState limit_state = LimitState::Normal;

    int px_milli = 0;
    int pc_milli = 0;
    int mx_milli = 0;
    int mn_milli = 0;

    int64_t bid1_amt_yuan = 0;
    int64_t ask1_amt_yuan = 0;
    int64_t amt_yuan = 0;
    // Shares, not lots. Must match RawTick::vol_units.
    int64_t vol_units = 0;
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
    int64_t cumulative_large_net_yuan = 0;

    int spd1m_bp = 0;
    int vec3m_bp = 0;
    int vec5m_bp = 0;
    int64_t amt2m_yuan = 0;
    int64_t amt5m_yuan = 0;

    MinuteRingState minute_ring;
    AuctionState auction;

    int last_written_px_milli = 0;
    int64_t last_written_amt_yuan = 0;
    int64_t last_written_ts_ms = 0;
    uint32_t dirty_mask = DIRTY_NONE;

    // q2:<symbol> is a cross-day Redis hash.  On the first tick of a new
    // session, force the writer to overwrite the prior session's auction
    // fields once, even when the new session has no auction facts.
    bool auction_fields_reset_pending = false;
};

}  // namespace tickd
