#include "model.hpp"

#include <cstdlib>
#include <iostream>
#include <random>
#include <set>
#include <vector>

namespace {

using namespace pq;
using Value = std::optional<Entry>;

struct Frame {
    int ms;
    Entries tree;
};

struct Expected {
    Changes changes;
    size_t pending = 0;
};

struct Timing {
    int quiet, bound;
};

size_t traces = 0, polls = 0, events = 0;

Value lookup(const Entries& tree, const Key& key) {
    const auto it = tree.find(key);
    if (it == tree.end()) return std::nullopt;
    return it->second;
}

// A qualifying suffix spans D milliseconds iff it covers the last sample at
// or before now-D and every sample since. There is no sample before poll 0.
// This definition works with duplicate timestamps and arbitrarily long gaps.
template<class Predicate>
bool covers(const std::vector<Frame>& frames, size_t index, int duration, Predicate predicate) {
    const int cutoff = frames[index].ms - duration;
    size_t first = index;
    while (first && frames[first].ms > cutoff) --first;
    if (frames[first].ms > cutoff) return false;
    for (size_t i = first; i <= index; ++i)
        if (!predicate(i)) return false;
    return true;
}

// Evaluate complete single-key histories independently, then combine their
// publications by poll. No pending candidate, timer or production diff logic.
std::vector<Expected> oracle(const Entries& initial, const std::vector<Frame>& frames,
                             Timing timing) {
    std::set<Key> keys;
    for (const auto& item : initial) keys.insert(item.first);
    for (const auto& frame : frames)
        for (const auto& item : frame.tree) keys.insert(item.first);

    std::vector<Expected> expected(frames.size());
    for (const auto& key : keys) {
        Value published = lookup(initial, key);
        std::vector<Value> values;
        for (const auto& frame : frames) values.push_back(lookup(frame.tree, key));
        for (size_t i = 0; i < frames.size(); ++i) {
            if (values[i] == published) continue;
            const bool quiet = covers(frames, i, timing.quiet,
                [&](size_t j) { return values[j] == values[i]; });
            const bool overdue = timing.bound > 0 && covers(frames, i, timing.bound,
                [&](size_t j) { return values[j] != published; });
            if (quiet || overdue) {
                expected[i].changes.emplace(key, Change{published, values[i]});
                published = values[i];
            } else {
                ++expected[i].pending;
            }
        }
    }
    return expected;
}

void compare(const Entries& initial, const std::vector<Frame>& frames, Timing timing) {
    ++traces;
    const auto expected = oracle(initial, frames, timing);
    Debouncer d(initial, Debouncer::Delay(timing.quiet), Debouncer::Delay(timing.bound));
    for (size_t i = 0; i < frames.size(); ++i) {
        ++polls;
        auto require = [&](bool ok, const char* why) {
            if (ok) return;
            std::cerr << "trace " << traces << ", poll " << i << " (" << frames[i].ms
                      << " ms, quiet " << timing.quiet << ", bound " << timing.bound
                      << "): " << why << '\n';
            std::exit(1);
        };
        const auto now = Debouncer::Time{} + Debouncer::Delay(frames[i].ms);
        const auto actual = d.observe(frames[i].tree, now);
        require(actual.size() == expected[i].changes.size(), "publication count");
        require(d.pending_count() == expected[i].pending, "pending count");
        for (const auto& [key, wanted] : expected[i].changes) {
            ++events;
            const auto it = actual.find(key);
            require(it != actual.end(), "publication key");
            require(it->second.before == wanted.before, "previous published value");
            require(it->second.after == wanted.after, "latest observed value");
        }
        if (i + 1 == frames.size()) {
            if (expected[i].pending) {
                bool refused = false;
                try { (void)std::move(d).release_settled(); }
                catch (const Error&) { refused = true; }
                require(refused, "unsettled checkpoint accepted");
            } else {
                require(std::move(d).release_settled() == frames[i].tree,
                        "settled checkpoint does not match last poll");
            }
        }
    }
}

const Key a{"A", "x"}, b{"B", "x"}, c{"A", "y"}, dkey{"A", "\xff"};
const Entry file{"file", 0600, 1, "x"}, edit{"file", 0600, 1, "y"};
const Entry chmod_only{"file", 0644, 1, "x"}, dir{"dir", 0755, 0, {}};

void boundaries() {
    // Four unsettled keys change on the exact bound. Publish the latest
    // deletion, addition, replacement and mode-only edit in one observation.
    const Entries initial{{a, file}, {c, dir}, {dkey, file}};
    compare(initial, {
        {100, {{a, edit}, {b, file}, {c, file}, {dkey, dir}}},
        {109, {{a, dir}, {b, edit}, {c, chmod_only}, {dkey, edit}}},
        {110, {{b, dir}, {c, edit}, {dkey, chmod_only}}},
        {111, initial}, // The pre-publication state is now a fresh change.
        {120, initial},
        {121, initial},
        {999, initial}
    }, {50, 10});

    // Reverting on the due poll cancels even an overdue burst. A second
    // observation at the same timestamp starts a completely new interval.
    compare({{a, file}}, {
        {0, {{a, edit}}}, {4, {}}, {20, {{a, file}}}, {20, {{a, dir}}},
        {29, {{a, edit}}}, {99, {}}, {100, {}}
    }, {30, 10});

    // Another key first changes after a long gap. Its age starts at that
    // observation. The earlier key reaches its quiet deadline independently.
    compare({}, {
        {500, {{a, file}}}, {505, {{a, file}, {b, dir}}},
        {509, {{b, edit}}}, {510, {{b, file}}}, {516, {{b, dir}}},
        {517, {{b, edit}}}, {518, {{a, dir}, {b, edit}}}
    }, {5, 12});
}

void exhaustive() {
    // Every initial state and every five-poll trace over absence, two file
    // values and a directory. Include shorter, equal, longer and disabled caps.
    const Entries states[] = {{}, {{a, file}}, {{a, edit}}, {{a, dir}}};
    const Timing plans[] = {{0, 0}, {0, 3}, {3, 0}, {3, 1}, {3, 3}, {3, 4}, {7, 4}, {7, 12}};
    for (unsigned code = 0; code < 4096; ++code) {
        unsigned digits = code;
        const auto& initial = states[digits % 4];
        std::vector<Frame> frames;
        for (int ms : {0, 1, 3, 4, 6}) {
            digits /= 4;
            frames.push_back({ms, states[digits % 4]});
        }
        for (auto timing : plans) compare(initial, frames, timing);
    }
}

void staggered() {
    std::mt19937 rng(0x626f756eU);
    const Key keys[] = {a, b, c, dkey};
    const Entry values[] = {file, edit, chmod_only, dir};
    const Entries initial{{b, edit}, {c, dir}};
    Entries tree = initial;
    std::vector<Frame> frames;
    int ms = 0;
    for (int i = 0; i < 1000; ++i) {
        ms += static_cast<int>(rng() % 11);
        for (const auto& key : keys) {
            const auto v = rng() % 8;
            if (v < 4) tree[key] = values[v];
            else if (v == 4) tree.erase(key);
        }
        frames.push_back({ms, tree});
    }
    frames.push_back({ms + 1000, tree});
    const Timing plans[] = {{0, 11}, {13, 0}, {13, 13}, {13, 33}, {50, 11}, {37, 101}};
    for (auto timing : plans) compare(initial, frames, timing);
}

} // namespace

int main() {
    boundaries();
    exhaustive();
    staggered();
    std::cout << "latency: " << traces << " histories, " << polls << " polls, "
              << events << " publications checked\n";
}
