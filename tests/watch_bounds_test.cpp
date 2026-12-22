#include "watch_bounds.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <type_traits>

namespace {

using Bounds = pq::WatchBounds;
using Clock = Bounds::Clock;
using Point = Clock::time_point;
using Tick = Clock::duration;
using Count = std::uint64_t;
static_assert(std::is_same_v<Clock, std::chrono::steady_clock>);

constexpr Count radix = Count{1} << 32;
constexpr Count half = Count{1} << 63;
constexpr Count maximum = std::numeric_limits<Count>::max();
constexpr Count day_ms = 86400000;
Count checks = 0;

// Keep the exact sum as two base-2^32 parts, with room in the high
// part for every carry in a finite trace. No saturation or sticky flag.
struct Total {
    Count high = 0, low = 0;

    void add(Count batch) {
        low += batch % radix;
        high += batch / radix + low / radix;
        low %= radix;
    }

    bool reached(Count limit) const {
        if (!limit) return false;
        if (high != limit / radix) return high > limit / radix;
        return low >= limit % radix;
    }
};

void trace(Point first, Count duration_ms, Count limit, Count a, Count b, Count c) {
    Bounds bounds(first, duration_ms, limit);
    const Bounds& timer = bounds;
    const auto ms = static_cast<std::int64_t>(duration_ms ? duration_ms : day_ms);
    const auto span = std::chrono::duration_cast<Tick>(std::chrono::milliseconds(ms));
    const Tick tick{1};
    const Point end = duration_ms ? first + span : Point::max();
    const std::array<Tick, 10> offsets{
        Tick::zero(), Tick::zero(), tick, span / 2, span - tick,
        span, span, span + tick, span * 2, span * 3
    };
    const std::array<Count, 10> batches{a, b, c, 0, 0, 0, 1, maximum, 0, maximum};
    Total total;
    for (std::size_t i = 0; i < offsets.size(); ++i) {
        auto check = [&](bool ok, const char* operation) {
            ++checks;
            if (ok) return;
            std::cerr << "watch bounds failure in " << operation << ", first tick "
                      << first.time_since_epoch().count() << ", duration ms " << duration_ms
                      << ", event limit " << limit << ", initial batches " << a << ',' << b
                      << ',' << c << ", observation " << i << '\n';
            std::exit(1);
        };
        const Point now = first + offsets[i];
        const bool expired = duration_ms != 0 && offsets[i] >= span;
        check(timer.expired(now) == expired, "expired");
        check(timer.wake_at(now) == std::min(now, end), "wake_at");
        check(timer.wake_at(Point::max()) == end, "unbounded wake");
        total.add(batches[i]);
        check(bounds.account(batches[i]) == total.reached(limit), "account");
        // A zero batch cannot clear a reached limit, and accounting on
        // either side of the deadline must leave the time bound unchanged.
        check(bounds.account(0) == total.reached(limit), "empty batch");
        check(timer.expired(now) == expired, "expiry after accounting");
        check(timer.wake_at(now + tick) == std::min(now + tick, end), "next tick");
    }
}

} // namespace

int main() {
    const std::array<Point, 3> starts{Point{}, Point{Tick{1}}, Point{Tick{123456789}}};
    const std::array<Count, 4> durations{0, 1, 137, day_ms};
    const std::array<Count, 12> limits{
        0, 1, 2, 3, 7, radix - 1, radix, radix + 1, half - 1, half, maximum - 1, maximum
    };
    const std::array<Count, 7> alphabet{0, 1, 3, radix - 1, radix, half, maximum};
    for (Point first : starts) {
        for (Count duration : durations) {
            for (Count limit : limits) {
                for (Count a : alphabet)
                    for (Count b : alphabet)
                        for (Count c : alphabet)
                            trace(first, duration, limit, a, b, c);
                // Reach equality with one final event precisely at expiry,
                // or cross the threshold by a batch that can exceed 64 bits
                // when added to the running total.
                const Count below = limit ? limit - 1 : maximum;
                trace(first, duration, limit, below, 0, 0);
                trace(first, duration, limit, below, 0, 1);
                trace(first, duration, limit, below, maximum, 0);
            }
        }
    }
    std::cout << "watch bounds: " << checks << " checks passed\n";
}
