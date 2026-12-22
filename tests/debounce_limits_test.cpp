#include "model.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <random>
#include <string_view>
#include <vector>

namespace {

using D = pq::Debouncer;
using Limits = pq::DebounceLimits;
using Count = std::uint64_t;
constexpr Count unlimited = std::numeric_limits<Count>::max();
using State = std::array<unsigned, 5>; // zero denotes absence
const pq::Key keys[] = {{"A", "x"}, {"B", "x"}, {"A", "z"}, {"A", "\xff"}, {"B", ".hidden"}};
const pq::Entry palette[] = {
    {}, {"file", 0644, 1, std::string(64, 'a')}, {"file", 0644, 1, std::string(64, 'b')},
    {"file", 0600, 1, std::string(64, 'a')}, {"dir", 0755, 0, {}}, {"symlink", 0777, 0, "x"}
};

struct Frame {
    int ms;
    State state;
    bool recovered = false;
};

struct Result {
    State published;
    std::size_t pending = 0, ready = 0;
    bool rejected = false;
};

std::size_t runs = 0, polls = 0, rejected = 0, probes = 0, checks = 0;

void require(bool ok, const char* reason) {
    ++checks;
    if (ok) return;
    std::cerr << "debounce limits failure in trace " << runs << ", poll " << polls
              << ", probe " << probes << " (" << reason << ")\n";
    std::exit(1);
}

pq::Entries entries(const State& state) {
    pq::Entries tree;
    for (std::size_t i = 0; i < state.size(); ++i)
        if (state[i]) tree.emplace(keys[i], palette[state[i]]);
    return tree;
}

bool matches(const std::optional<pq::Entry>& value, unsigned code) {
    return code ? value && *value == palette[code] : !value;
}

struct Oracle {
    State published;
    int quiet, bound;
    Limits limits;
    std::vector<Frame> accepted;
    std::size_t pending = 0;

    // Ask whether a suffix of *accepted* samples covers the interval.
    // A recovery is the earliest possible witness to quietness, but it
    // imposes no such barrier on continuous divergence from publication.
    bool covers(const Frame& now, std::size_t i, int duration, bool same) const {
        if (!duration) return true;
        if (same && now.recovered) return false;
        for (auto p = accepted.rbegin(); p != accepted.rend(); ++p) {
            if (same ? p->state[i] != now.state[i] : p->state[i] == published[i]) break;
            if (p->ms <= now.ms - duration) return true;
            if (same && p->recovered) break;
        }
        return false;
    }

    Result predict(const Frame& now) const {
        Result out{published};
        for (std::size_t i = 0; i < published.size(); ++i) {
            if (now.state[i] == published[i]) continue;
            if (covers(now, i, quiet, true) || (bound && covers(now, i, bound, false))) {
                out.published[i] = now.state[i];
                ++out.ready;
            } else {
                ++out.pending;
            }
        }
        out.rejected = out.pending > limits.pending || out.ready > limits.settled;
        return out;
    }
};

Result compare(D& subject, const Oracle& model, const Frame& now) {
    const auto wanted = model.predict(now);
    pq::Changes actual;
    try {
        actual = subject.observe(entries(now.state), D::Time{} + D::Delay{now.ms}, now.recovered);
    } catch (const pq::Error& error) {
        require(wanted.rejected, "unexpected rejection at or below capacity");
        const std::string_view message(error.what());
        const bool pending = wanted.pending > model.limits.pending;
        const bool ready = wanted.ready > model.limits.settled;
        require((pending && message.find("--limit-pending") != std::string_view::npos) ||
                (ready && message.find("--limit-settled") != std::string_view::npos),
                "wrong limit diagnostic");
        require(subject.pending_count() == model.pending, "rejection changed pending count");
        return wanted;
    }
    require(!wanted.rejected, "over-limit poll accepted");
    require(subject.pending_count() == wanted.pending, "pending count");
    require(actual.size() == wanted.ready, "settled batch size");
    for (std::size_t i = 0; i < model.published.size(); ++i) {
        if (model.published[i] == wanted.published[i]) continue;
        const auto found = actual.find(keys[i]);
        require(found != actual.end(), "missing settled key");
        require(matches(found->second.before, model.published[i]), "wrong before value");
        require(matches(found->second.after, wanted.published[i]), "wrong after value");
    }
    return wanted;
}

// Branch from a rejected poll without perturbing the primary trace. Isolate
// one old candidate at a time so even a small batch cap cannot mask a
// damaged value or clock. Test both an unchanged and a new candidate.
void probe_failure(const D& subject, const Oracle& model, int ms) {
    if (!model.pending) {
        auto copy = subject;
        require(std::move(copy).release_settled() == entries(model.published),
                "rejection changed checkpoint");
        return;
    }
    const auto& old = model.accepted.back().state;
    for (std::size_t i = 0; i < old.size(); ++i) {
        if (old[i] == model.published[i]) continue;
        auto state = model.published;
        for (unsigned value : {old[i], old[i] == 4 ? 5u : 4u}) {
            state[i] = value;
            for (int offset = 0; offset <= model.quiet + 1; ++offset) {
                ++probes;
                auto copy = subject;
                compare(copy, model, {ms + offset, state});
            }
        }
    }
}

void trace(State initial, int quiet, int bound, Limits limits,
           const std::vector<Frame>& samples, bool probe = true) {
    ++runs;
    Oracle model{initial, quiet, bound, limits, {}};
    D subject(entries(initial), D::Delay{quiet}, D::Delay{bound}, limits);
    for (const auto& sample : samples) {
        ++polls;
        const auto result = compare(subject, model, sample);
        if (result.rejected) {
            ++rejected;
            if (probe) probe_failure(subject, model, sample.ms);
        } else {
            model.accepted.push_back(sample);
            model.published = result.published;
            model.pending = result.pending;
        }
    }
    // Revert every outstanding candidate. The last input might itself have
    // failed, so the expected checkpoint comes only from the oracle.
    compare(subject, model, {samples.back().ms, model.published});
    require(std::move(subject).release_settled() == entries(model.published),
            "wrong checkpoint after cancellation");
}

void boundaries() {
    require(Limits{}.pending == unlimited && Limits{}.settled == unlimited, "limit defaults");
    // Pending capacity applies only to survivors. Zero quiet time permits
    // immediate publication even at a pending limit of zero. A mode-only
    // change and a hidden path count before any downstream report filter.
    trace({1}, 0, 0, {0, 1}, {{0, {1}}, {0, {3, 0, 0, 0, 2}}, {0, {3}},
                                {1, {3, 0, 0, 0, 2}}, {2, {}}, {2, {3}}});
    trace({}, 5, 0, {0, 0}, {{0, {1}}, {99, {1}}, {100, {}}});
    trace({}, 5, 0, {1, 0}, {{0, {1}}, {5, {1, 2, 3}}, {5, {1}}, {6, {}}, {6, {2}}});

    // A ready key plus two fresh candidates fails. Retry at precisely
    // the same time with one fewer key to fill both capacities exactly.
    trace({}, 5, 0, {1, 1}, {{0, {1}}, {5, {1, 2, 3}}, {5, {1, 2}},
                               {10, {4, 2}}, {15, {4, 2}}, {20, {}}});
    // One key reverts as another starts. Neither the old key nor a
    // rejected replacement should consume a slot or reset a deadline.
    trace({}, 7, 9, {1, 1}, {{0, {0, 1}}, {2, {2}}, {4, {4, 1}}, {9, {2}},
                               {10, {}}, {17, {}}, {17, {5}}, {24, {5}}});

    // A failed settled batch must preserve both candidates, including
    // a deletion. Retrying just one key publishes an exact before value.
    trace({1, 4}, 5, 0, {2, 1}, {{0, {2}}, {5, {2, 0, 5}}, {5, {1}},
                                  {6, {2}}, {11, {2}}, {12, {3, 4}}});
    // A rejected recovery cannot reset quiet time. A successful recovery
    // does, but the original maximum deadline still forces the latest value.
    trace({}, 10, 12, {1, 1}, {{0, {1}}, {6, {1, 2}, true}, {10, {1}},
                                 {11, {2}}, {20, {2}, true}, {21, {2}},
                                 {23, {4, 1, 3}, true}, {23, {5}, true}});
    trace({1, 2, 3, 4, 5}, 5, 3, {unlimited, unlimited},
          {{0, {0, 1, 4, 5, 3}}, {3, {4, 0, 5, 2, 1}, true}, {6, {}}, {9, {}}});
}

void simulation() {
    std::mt19937 random(0x514c494dU);
    const Count caps[] = {0, 1, 2, 4, unlimited};
    const std::pair<int, int> timings[] = {{0, 0}, {4, 0}, {4, 7}, {8, 4}};
    const State initial{1, 0, 4, 5, 3};
    for (int trial = 0; trial < 8; ++trial) {
        std::vector<Frame> samples;
        State state = initial;
        int ms = 0;
        for (int j = 0; j < 25; ++j) {
            ms += static_cast<int>(random() % 6);
            for (auto& value : state) {
                const auto choice = random() % 16;
                if (choice < 6) value = static_cast<unsigned>(choice);
            }
            samples.push_back({ms, state, random() % 5 == 0});
        }
        for (const auto& [quiet, bound] : timings)
            for (Count pending : caps)
                for (Count settled : caps)
                    trace(initial, quiet, bound, {pending, settled}, samples, false);
    }
}

} // namespace

int main() {
    boundaries();
    simulation();
    std::cout << "debounce limits: " << runs << " traces, " << polls << " polls, "
              << rejected << " rejected, " << probes << " follow-up probes, "
              << checks << " checks passed\n";
}
