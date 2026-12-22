#pragma once

#include <unistd.h>
#include <utility>

namespace pq {

// Single ownership, including when openat operations or serialization fail.
class Fd {
    int fd_;
public:
    explicit Fd(int fd = -1) : fd_(fd) {}
    Fd(const Fd&) = delete;
    Fd& operator=(const Fd&) = delete;
    Fd(Fd&& other) noexcept : fd_(other.release()) {}
    Fd& operator=(Fd&& other) noexcept {
        if (this != &other) {
            reset();
            fd_ = other.release();
        }
        return *this;
    }
    ~Fd() { reset(); }
    void reset() { if (fd_ >= 0) ::close(std::exchange(fd_, -1)); }
    int get() const { return fd_; }
    int release() { return std::exchange(fd_, -1); }
};

} // namespace pq
