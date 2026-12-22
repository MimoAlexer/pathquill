#include "model.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <optional>
#include <random>
#include <string>
#include <utility>

namespace {

using D = pq::Debouncer;
using Stats = pq::DebounceStats;
using Limits = pq::DebounceLimits;
using Count = std::uint64_t;
using Counts = std::array<Count, 6>;
using State = std::array<unsigned, 6>; // zero denotes absence
const pq::Key keys[] = {{"A", "x"}, {"B", "x"}, {"A", "z"}, {"B", ".cache"},
                        {"A", "\xff"}, {"B", "other"}};
const pq::Entry values[] = {
    {}, {"file", 0644, 1, std::string(64, 'a')}, {"file", 0644, 1, std::string(64, 'b')},
    {"file", 0600, 1, std::string(64, 'a')}, {"dir", 0755, 0, {}}, {"symlink", 0777, 0, "x"}
};

Count traces = 0, polls = 0, refusals = 0, checks = 0;
constexpr Count high = std::numeric_limits<Count>::max();
const Stats marker{high, high - 1, high - 2, high - 3, high - 4, high - 5};

Counts counters(const Stats& s) {
    return {s.started, s.updated, s.canceled, s.pending, s.settled, s.forced};
}

void require(bool ok, const char* why) {
    ++checks;
    if (ok) return;
    std::cerr << "debounce stats failure in trace " << traces << ", poll " << polls
              << " (" << why << ")\n";
    std::exit(1);
}

pq::Entries tree(const State& state) {
    pq::Entries result;
    for (std::size_t i = 0; i < state.size(); ++i)
        if (state[i]) result.emplace(keys[i], values[state[i]]);
    return result;
}

// Independent discrete-time simulation. Advance elapsed durations by
// the gap between accepted samples. No map of pending changes or deadlines.
struct Model {
    State published, previous;
    int clock = 0;
    std::array<int, 6> away{}, unchanged{};

    Stats advance(int ms, const State& now, bool recovered, int quiet, int bound) {
        Stats counts{};
        const int gap = ms - clock;
        for (std::size_t i = 0; i < now.size(); ++i) {
            const bool active = published[i] != previous[i];
            const bool changed = previous[i] != now[i];
            if (now[i] == published[i]) {
                if (active) ++counts.canceled;
                continue;
            }
            if (!active) ++counts.started;
            else if (changed) ++counts.updated;
            away[i] = active ? away[i] + gap : 0;
            unchanged[i] = active && !changed && !recovered ? unchanged[i] + gap : 0;
            if (unchanged[i] >= quiet) {
                published[i] = now[i];
            } else if (bound && away[i] >= bound) {
                published[i] = now[i];
                ++counts.forced;
            } else {
                ++counts.pending;
                continue;
            }
            ++counts.settled;
        }
        clock = ms;
        previous = now;
        return counts;
    }
};

class Trace {
    Model model;
    int quiet, bound;
    Limits limits;
    D measured, plain;

public:
    Trace(State initial, int delay, int maximum, Limits caps = {})
        : model{initial, initial}, quiet(delay), bound(maximum), limits(caps),
          measured(tree(initial), D::Delay{delay}, D::Delay{maximum}, caps), plain(measured) {
        ++traces;
    }

    std::optional<Counts> poll(int ms, const State& now, bool recovered = false) {
        ++polls;
        auto next = model;
        const auto expected = next.advance(ms, now, recovered, quiet, bound);
        const bool accepted = expected.pending <= limits.pending && expected.settled <= limits.settled;
        const Count prior = measured.pending_count();
        const auto input = tree(now);
        const auto time = D::Time{} + D::Delay{ms};
        Stats metrics = marker;
        auto observe = [&](D& subject, Stats* sink) -> std::optional<pq::Changes> {
            try {
                if (!sink && polls % 2) return subject.observe(input, time, recovered);
                return subject.observe(input, time, recovered, sink);
            } catch (const pq::Error&) {
                return std::nullopt;
            }
        };
        const auto report = observe(measured, &metrics);
        const auto control = observe(plain, nullptr);
        require(report.has_value() == accepted && control.has_value() == accepted, "acceptance");
        require(measured.pending_count() == plain.pending_count(), "observer altered pending count");
        if (!accepted) {
            ++refusals;
            require(counters(metrics) == counters(marker), "rejected poll wrote metrics");
            require(measured.pending_count() == prior, "rejected poll changed pending count");
            return std::nullopt;
        }

        require(counters(metrics) == counters(expected), "per-poll counters");
        require(metrics.pending == measured.pending_count(), "pending gauge");
        require(metrics.settled == report->size() && metrics.settled == control->size(), "batch size");
        require(prior + metrics.started == metrics.canceled + metrics.settled + metrics.pending,
                "candidate conservation");
        require(metrics.forced <= metrics.settled && metrics.updated + metrics.canceled <= prior,
                "counter subsets");
        Count changed = 0;
        for (std::size_t i = 0; i < now.size(); ++i) {
            if (model.previous[i] != now[i]) ++changed;
            if (model.published[i] == next.published[i]) continue;
            const auto a = report->find(keys[i]);
            const auto b = control->find(keys[i]);
            require(a != report->end() && b != control->end(), "wrong published key");
            require(a->second.before == b->second.before && a->second.after == b->second.after,
                    "observer altered publication");
        }
        require(metrics.started + metrics.updated + metrics.canceled == changed,
                "all input changes classified exactly once");
        model = next;
        return counters(metrics);
    }
};

void examples() {
    require(counters(Stats{}) == Counts{}, "nonzero defaults");
    Trace immediate({1, 1, 2, 3, 4, 0}, 0, 1, {0, 6});
    require(immediate.poll(0, {3, 0, 4, 2, 5, 1}) == Counts{6, 0, 0, 0, 6, 0},
            "immediate starts include deletion, replacement and mode changes");
    require(immediate.poll(0, {3, 0, 4, 2, 5, 1}, true) == Counts{}, "stale counters");

    // At 10 ms one updated value is forced. Another meets both deadlines
    // and must count as quiet. Two keys revert, one updates and one starts.
    Trace mixed({}, 5, 10);
    mixed.poll(0, {1, 1});
    mixed.poll(5, {2, 2, 1});
    mixed.poll(9, {2, 2, 1, 1, 1});
    require(mixed.poll(10, {3, 2, 0, 2, 0, 1}) == Counts{1, 2, 2, 2, 2, 1},
            "simultaneous lifecycle transitions");
    require(mixed.poll(11, {3, 2, 0, 2, 0, 1}, true) == Counts{0, 0, 0, 2, 0, 0},
            "recovery is not an update");
    mixed.poll(15, {3, 2, 0, 2, 0, 1});
    require(mixed.poll(16, {3, 2, 0, 2, 0, 1}) == Counts{0, 0, 0, 0, 2, 0},
            "quiet time restarted after recovery");

    Trace recovered({}, 6, 9);
    recovered.poll(0, {1});
    recovered.poll(5, {1}, true);
    require(recovered.poll(9, {1}) == Counts{0, 0, 0, 0, 1, 1}, "forced unchanged candidate");
    recovered.poll(10, {2});
    require(recovered.poll(19, {1}, true) == Counts{0, 0, 1, 0, 0, 0},
            "overdue reversion cancels");

    Trace guarded({}, 4, 8, {2, 1});
    guarded.poll(0, {1, 1});
    require(!guarded.poll(2, {0, 2, 3, 1}, true), "pending overflow");
    require(!guarded.poll(4, {1, 1, 5}), "settled overflow");
    require(guarded.poll(4, {1, 0, 1}) == Counts{1, 0, 1, 1, 1, 0}, "retry after both limits");
}

void simulation() {
    std::mt19937 random(0x53544154U);
    const std::pair<int, int> timings[] = {{0, 0}, {5, 0}, {4, 9}, {9, 4}};
    const Limits caps[] = {{}, {0, 3}, {3, 0}, {3, 2}, {5, 1}, {6, 6}};
    const State initial{1, 2, 3, 0, 4, 5};
    for (int trial = 0; trial < 12; ++trial) {
        const auto seed = random();
        for (const auto& [quiet, bound] : timings) {
            for (auto limit : caps) {
                std::mt19937 choices(seed);
                Trace trace(initial, quiet, bound, limit);
                State state = initial;
                int ms = 0;
                for (int poll = 0; poll < 48; ++poll) {
                    ms += static_cast<int>(choices() % 6);
                    for (auto& value : state) {
                        const auto choice = choices() % 16;
                        if (choice < 6) value = static_cast<unsigned>(choice);
                    }
                    trace.poll(ms, state, choices() % 5 == 0);
                }
            }
        }
    }
}

} // namespace

int main() {
    examples();
    simulation();
    std::cout << "debounce stats: " << traces << " traces, " << polls << " polls, "
              << refusals << " rejected, " << checks << " checks passed\n";
}
