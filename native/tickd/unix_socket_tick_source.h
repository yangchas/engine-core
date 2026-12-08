#pragma once

#include <chrono>
#include <string>
#include <vector>

#include "config_v2.h"
#include "tick_source.h"

namespace tickd {

class UnixSocketTickSource final : public ITickSource {
public:
    explicit UnixSocketTickSource(const ConfigV2& config);
    ~UnixSocketTickSource() override;
    bool start() override;
    void stop() override;
    TickSourceResult next_batch() override;
    RuntimeMode mode() const override { return RuntimeMode::Live; }
    std::string error_message() const override { return last_error_; }

private:
    void close_client();
    void try_connect();
    TickSourceResult take_frame();
    ConfigV2 config_;
    int listen_fd_ = -1;
    int client_fd_ = -1;
    bool started_ = false;
    bool connecting_ = false;
    uint32_t seq_no_ = 0;
    std::string bound_path_;
    std::string last_error_;
    std::vector<char> buffer_;
    std::chrono::steady_clock::time_point next_retry_{};
    std::chrono::steady_clock::time_point connect_deadline_{};
};

}  // namespace tickd
