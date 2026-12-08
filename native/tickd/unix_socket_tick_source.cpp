#include "unix_socket_tick_source.h"

#include <algorithm>
#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include "rabbitmq_batch_decoder.h"

namespace tickd {
namespace {
constexpr uint32_t kMaxBody = 32U * 1024U * 1024U;

int make_socket() {
    const int fd = ::socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) return -1;
    const int flags = ::fcntl(fd, F_GETFL, 0);
    const int fd_flags = ::fcntl(fd, F_GETFD, 0);
    if (flags < 0 || fd_flags < 0 || ::fcntl(fd, F_SETFL, flags | O_NONBLOCK) < 0 ||
        ::fcntl(fd, F_SETFD, fd_flags | FD_CLOEXEC) < 0) {
        ::close(fd);
        return -1;
    }
    return fd;
}
uint32_t body_length(const std::vector<char>& data) {
    return (static_cast<uint32_t>(static_cast<unsigned char>(data[0])) << 24) |
           (static_cast<uint32_t>(static_cast<unsigned char>(data[1])) << 16) |
           (static_cast<uint32_t>(static_cast<unsigned char>(data[2])) << 8) |
           static_cast<uint32_t>(static_cast<unsigned char>(data[3]));
}
}  // namespace

UnixSocketTickSource::UnixSocketTickSource(const ConfigV2& config) : config_(config) {}
UnixSocketTickSource::~UnixSocketTickSource() { stop(); }

bool UnixSocketTickSource::start() {
    if (started_) return true;
#if !defined(TICKD_ENABLE_PROTOBUF) || !defined(TICKD_ENABLE_ZLIB)
    last_error_ = "Unix socket source requires protobuf and zlib support";
    return false;
#else
    const std::string& path = config_.unix_socket.socket_path;
    sockaddr_un address{};
    if (path.empty() || path.size() >= sizeof(address.sun_path) || path.find('\0') != std::string::npos) {
        last_error_ = "invalid Unix socket path";
        return false;
    }
    address.sun_family = AF_UNIX;
    std::memcpy(address.sun_path, path.c_str(), path.size() + 1);
    if (config_.unix_socket.listen_mode) {
        listen_fd_ = make_socket();
        if (listen_fd_ < 0) { last_error_ = "Unix socket creation failed"; return false; }
        if (::unlink(path.c_str()) < 0 && errno != ENOENT) {
            last_error_ = "Unix socket unlink failed";
            stop();
            return false;
        }
        if (::bind(listen_fd_, reinterpret_cast<sockaddr*>(&address), sizeof(address)) < 0) {
            last_error_ = "Unix socket bind failed";
            stop();
            return false;
        }
        bound_path_ = path;
        if (::listen(listen_fd_, 4) < 0) {
            last_error_ = "Unix socket listen failed";
            stop();
            return false;
        }
    }
    started_ = true;
    if (!config_.unix_socket.listen_mode) try_connect();
    return true;
#endif
}

void UnixSocketTickSource::close_client() {
    if (client_fd_ >= 0) ::close(client_fd_);
    client_fd_ = -1;
    connecting_ = false;
    buffer_.clear();
    if (!config_.unix_socket.listen_mode)
        next_retry_ = std::chrono::steady_clock::now() + std::chrono::milliseconds(1000);
}
void UnixSocketTickSource::stop() {
    close_client();
    if (listen_fd_ >= 0) ::close(listen_fd_);
    listen_fd_ = -1;
    if (!bound_path_.empty()) ::unlink(bound_path_.c_str());
    bound_path_.clear();
    started_ = false;
}
void UnixSocketTickSource::try_connect() {
    if (client_fd_ >= 0 || std::chrono::steady_clock::now() < next_retry_) return;
    client_fd_ = make_socket();
    if (client_fd_ < 0) { close_client(); return; }
    sockaddr_un address{};
    address.sun_family = AF_UNIX;
    std::memcpy(address.sun_path, config_.unix_socket.socket_path.c_str(), config_.unix_socket.socket_path.size() + 1);
    if (::connect(client_fd_, reinterpret_cast<sockaddr*>(&address), sizeof(address)) == 0) return;
    if (errno == EINPROGRESS || errno == EALREADY) {
        connecting_ = true;
        connect_deadline_ = std::chrono::steady_clock::now() +
            std::chrono::milliseconds(std::max(config_.unix_socket.connect_timeout_ms, 1));
        return;
    }
    close_client();
}

TickSourceResult UnixSocketTickSource::take_frame() {
    TickSourceResult result;
    if (buffer_.size() < 4) return result;
    const uint32_t length = body_length(buffer_);
    if (length == 0 || length > kMaxBody) { close_client(); return result; }
    if (buffer_.size() < static_cast<std::size_t>(length) + 4) return result;
    std::vector<char> body(buffer_.begin() + 4, buffer_.begin() + 4 + length);
    buffer_.erase(buffer_.begin(), buffer_.begin() + 4 + length);
    auto decoded = RabbitMqBatchDecoder::decode_body(body, ++seq_no_, result.batch);
    result.source_stats = decoded.build_stats;
    if (decoded.ok) result.status = TickSourceStatus::Ok;
    else {
        last_error_ = decoded.error;
        result.error_msg = last_error_.c_str();
        result.status = decoded.build_stats.input_count > 0 &&
            decoded.build_stats.rejected_count == decoded.build_stats.input_count ?
            TickSourceStatus::Skipped : TickSourceStatus::Error;
    }
    return result;
}

TickSourceResult UnixSocketTickSource::next_batch() {
    TickSourceResult result;
    if (!started_) { last_error_ = "Unix socket source not started"; result.status = TickSourceStatus::Error; result.error_msg = last_error_.c_str(); return result; }
    if (buffer_.size() >= 4) {
        const uint32_t length = body_length(buffer_);
        if (length == 0 || length > kMaxBody || buffer_.size() >= static_cast<std::size_t>(length) + 4)
            return take_frame();
    }
    const int timeout = std::min(config_.unix_socket.consume_timeout_ms > 0 ? config_.unix_socket.consume_timeout_ms : 250, 250);
    if (listen_fd_ < 0 && client_fd_ < 0) try_connect();
    const int fd = client_fd_ >= 0 ? client_fd_ : listen_fd_;
    if (fd < 0) { ::poll(nullptr, 0, timeout); return result; }
    pollfd event{fd, static_cast<short>(connecting_ ? POLLOUT : POLLIN), 0};
    const int ready = ::poll(&event, 1, timeout);
    if (ready <= 0) {
        if (connecting_ && std::chrono::steady_clock::now() >= connect_deadline_) close_client();
        return result;
    }
    if (connecting_) {
        int error = 0; socklen_t size = sizeof(error);
        if (::getsockopt(client_fd_, SOL_SOCKET, SO_ERROR, &error, &size) < 0 || error != 0) { close_client(); return result; }
        connecting_ = false;
        return result;
    }
    if (client_fd_ < 0) {
        const int accepted = ::accept(listen_fd_, nullptr, nullptr);
        if (accepted < 0) return result;
        const int flags = ::fcntl(accepted, F_GETFL, 0);
        const int fd_flags = ::fcntl(accepted, F_GETFD, 0);
        if (flags < 0 || fd_flags < 0 || ::fcntl(accepted, F_SETFL, flags | O_NONBLOCK) < 0 ||
            ::fcntl(accepted, F_SETFD, fd_flags | FD_CLOEXEC) < 0) { ::close(accepted); return result; }
        client_fd_ = accepted;
        return result;
    }
    char chunk[65536];
    const ssize_t n = ::recv(client_fd_, chunk, sizeof(chunk), 0);
    if (n > 0) {
        buffer_.insert(buffer_.end(), chunk, chunk + n);
        return take_frame();
    }
    if (n == 0 || (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)) close_client();
    return result;
}
}  // namespace tickd
