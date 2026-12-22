#include "model.hpp"
#include "watch_bounds.hpp"

#include <array>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <utility>

namespace {

using Bounds = pq::WatchBounds;
using Point = Bounds::Clock::time_point;
using Count = std::uint64_t;
using namespace std::chrono_literals;

Count traces = 0, polls = 0, checks = 0;

void require(bool ok, const char* why) {
    ++checks;
    if (ok) return;
    std::cerr << "wait-settled failure in trace " << traces << ", poll " << polls
              << " (" << why << ")\n";
    std::exit(1);
}

void histories() {
    // Every five-poll history with 0, 1 or 2 selected events and either
    // pending state. Keep observing after true to distinguish the sticky
    // event threshold from the current poll's non-sticky pending state.
    constexpr unsigned histories_count = 6 * 6 * 6 * 6 * 6;
    for (unsigned code = 0; code < histories_count; ++code) {
        for (Count limit : {0u, 1u, 3u, 5u, 11u}) {
            ++traces;
            Bounds legacy(Point{}, 0, limit);
            Bounds eager(Point{}, 0, limit, false);
            Bounds wait(Point{}, 0, limit, true);
            unsigned digits = code;
            Count total = 0;
            for (int i = 0; i < 5; ++i) {
                ++polls;
                const Count batch = digits % 3;
                const bool pending = digits % 6 >= 3;
                digits /= 6;
                total += batch; // at most ten events in this model
                const bool reached = limit != 0 && total >= limit;
                require(legacy.account(batch) == reached, "default event stop");
                require(eager.account(batch, pending) == reached, "legacy mode used pending flag");
                require(wait.account(batch, pending) == (!pending && total >= limit),
                        "wrong settlement gate");
            }
        }
    }
}

void boundaries() {
    ++traces;
    constexpr Count max = std::numeric_limits<Count>::max();
    const Point start = Point{} + 11ms;
    Bounds exact(start, 7, max, true);
    require(!exact.account(max - 1), "below threshold with an idle tree");
    require(!exact.account(1, true), "exact threshold while pending");
    require(!exact.account(0, true), "quiet report while pending");
    require(!exact.account(max, true), "overflow after crossing");
    require(exact.wake_at(start + 5ms) == start + 5ms, "next interval changed");
    require(exact.wake_at(Point::max()) == start + 7ms, "deadline shifted");
    require(!exact.expired(start + 6ms) && exact.expired(start + 7ms),
            "pending extended duration");
    require(exact.account(0), "default no-pending poll lost threshold");
    require(!exact.account(0, true), "pending state was latched");
    require(exact.account(0, false), "threshold was cleared on resuming");

    ++traces;
    Bounds overshoot(start, 0, max, true);
    require(!overshoot.account(max - 2, false), "early overshoot");
    require(!overshoot.account(8, true), "overflowing batch stopped before settlement");
    require(overshoot.account(0), "overflowing batch failed to latch");
    require(!overshoot.expired(Point::max()), "event latch created a deadline");
    Bounds idle(start, 0, 0, true);
    require(idle.account(0), "idle first poll needs no event");
    require(!idle.account(max, true), "unlimited budget bypassed settlement");
    require(idle.account(0), "idle after pending");
}

void filtered_tree() {
    ++traces;
    // A visible path publishes at 5 ms. A newly pending key in another
    // root is invisible to the report and survives a recovery gap.
    const pq::Key visible{"app", "out"}, hidden{"cache", "out"};
    const pq::Entry file{"file", 0644, 1, std::string(64, 'a')};
    const pq::Entry mode{"file", 0600, 1, std::string(64, 'a')};
    const pq::Entry dir{"dir", 0755, 0, {}};
    const pq::Entries first{{visible, file}};
    const pq::Entries both{{visible, file}, {hidden, file}};
    const pq::Entries noisy{{visible, file}, {hidden, mode}};
    const pq::Entries final{{visible, file}, {hidden, dir}};
    pq::Debouncer debounce({}, 5ms, 12ms);
    Bounds idle(Point{}, 0, 0, true), one(Point{}, 0, 1, true), two(Point{}, 0, 2, true);
    Bounds eager(Point{}, 0, 1);

    struct Poll {
        int ms;
        pq::Entries tree;
        bool recovered;
        Count selected, pending, forced, canceled;
    };
    const Poll samples[] = {
        {0, first, false, 0, 1, 0, 0},
        {5, both, false, 1, 1, 0, 0},
        {9, noisy, false, 0, 1, 0, 0},
        {13, noisy, true, 0, 1, 0, 0},
        {17, final, false, 0, 0, 1, 0}, // only the hidden key settles
        {18, {{hidden, dir}}, false, 0, 1, 0, 0},
        {19, final, false, 0, 0, 0, 1}  // a reversion drains without a publication
    };
    for (const auto& sample : samples) {
        ++polls;
        pq::DebounceStats stats;
        const auto time = Point{} + std::chrono::milliseconds(sample.ms);
        const auto changes = debounce.observe(sample.tree, time, sample.recovered, &stats);
        const Count selected = changes.count(visible);
        const bool pending = debounce.pending_count() != 0;
        require(selected == sample.selected && stats.pending == sample.pending &&
                stats.forced == sample.forced && stats.canceled == sample.canceled,
                "unexpected debounce timeline");
        require(changes.size() == sample.selected + sample.forced, "unexpected publication");
        require(idle.account(selected, pending) == (sample.pending == 0), "idle stop");
        require(eager.account(selected, pending) == (sample.ms >= 5), "ordinary threshold");
        require(one.account(selected, pending) == (sample.ms == 17 || sample.ms == 19),
                "selected threshold with hidden work");
        require(!two.account(selected, pending), "hidden publication counted as selected");
    }
    require(std::move(debounce).release_settled() == final, "unexpected final checkpoint");
}

} // namespace

int main() {
    histories();
    boundaries();
    filtered_tree();
    std::cout << "wait settled: " << traces << " traces, " << polls << " simulated polls, "
              << checks << " checks passed\n";
}
