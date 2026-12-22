#pragma once

#include <atomic>

namespace pq {

// The signal handler records the number only. Read loops and publication
// boundaries unwind normally so that private staging files can be released.
static_assert(std::atomic<int>::is_always_lock_free, "signal flag must be lock-free");
inline std::atomic<int> stop_requested{0};
struct Interrupted { bool recovering = false; };

inline void check_interrupt() {
    if (stop_requested.load(std::memory_order_relaxed)) throw Interrupted{};
}

} // namespace pq
