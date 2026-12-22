#pragma once

#include <chrono>
#include <cstdint>

namespace pq {

// The duration governs whether another poll can start. The event budget
// is assessed only after the full current batch has been published.
class WatchBounds {
public:
    using Clock = std::chrono::steady_clock;
    using Time = Clock::time_point;

    WatchBounds(Time first_observed, uint64_t duration_ms, uint64_t max_events,
                bool wait_settled = false)
        : remaining_(max_events), timed_(duration_ms != 0), counted_(max_events != 0),
          wait_settled_(wait_settled) {
        if (timed_) {
            // The CLI validates the interval against its one-day maximum.
            const auto interval = std::chrono::milliseconds(duration_ms);
            deadline_ = first_observed > Time::max() - interval
                ? Time::max() : first_observed + interval;
        }
    }

    bool expired(Time now) const {
        return timed_ && now >= deadline_;
    }

    Time wake_at(Time next) const {
        return next > deadline_ ? deadline_ : next;
    }

    bool account(uint64_t selected_batch, bool has_pending = false) {
        if (!counted_) return wait_settled_ && !has_pending;
        // Subtract instead of accumulating, so a limit near UINT64_MAX
        // remains exact even if the last batch exceeds it.
        remaining_ = selected_batch >= remaining_ ? 0 : remaining_ - selected_batch;
        // Zero remains latched while unrelated candidates settle. A poll
        // that only cancels hidden edits can finish a triggered watch.
        return remaining_ == 0 && (!wait_settled_ || !has_pending);
    }

private:
    Time deadline_ = Time::max();
    uint64_t remaining_;
    const bool timed_, counted_, wait_settled_;
};

} // namespace pq
