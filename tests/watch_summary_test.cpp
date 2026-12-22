// Compare incremental watch summaries to full recomputation after each
// simulated settlement. No filesystem or real-time sleeps are needed.
#include "report.hpp"

#include <iostream>
#include <limits>
#include <random>
#include <sstream>

namespace {
using namespace pq;

void require(bool value, const char* reason) {
    if (!value) throw Error(reason);
}

Entry file(uint64_t size, unsigned mode = 0644) {
    return {"file", mode, size, std::string(64, static_cast<char>('a' + size % 6))};
}

void edges() {
    const Policy policy{{"a", "z"}, {}, {}};
    Selector selected({}, policy);
    ReportOptions options;
    options.summary = true;
    const auto top = std::numeric_limits<uint64_t>::max();
    const auto large = top / 2;
    Entries previous{{{"z", "b"}, file(large)}, {{"z", "c"}, file(large)},
                     {{"z", "d"}, file(1)}};
    WatchSummary state(selected, options, previous);
    Changes rotation{{{"z", "a"}, {std::nullopt, file(large)}},
                     {{"z", "c"}, {file(large), std::nullopt}}};
    std::ostringstream sink;
    require(state.publish(sink, rotation, 17) == 2, "rotation must count both selected events");
    require(sink.str().find("\"bytes_before\":18446744073709551615,"
                            "\"bytes_after\":18446744073709551615,\"bytes_delta\":0}")
                != std::string::npos, "cancellation near maximum failed");

    // A later label must fail before the first valid row is emitted.
    Changes overflow{{{"a", "show"}, {std::nullopt, file(1)}},
                     {{"z", "more"}, {std::nullopt, file(1)}}};
    sink.str("");
    bool rejected = false;
    try {
        state.publish(sink, overflow, 18);
    } catch (const Error&) { rejected = true; }
    require(rejected && sink.str().empty(), "overflow released a partial batch");
    previous.emplace(Key{"z", "excess"}, file(1));
    rejected = false;
    try {
        WatchSummary invalid(selected, options, previous);
    } catch (const Error&) { rejected = true; }
    require(rejected, "baseline overflow not rejected");

    Selection only_a;
    only_a.labels.push_back("a");
    Selector subset(only_a, policy);
    WatchSummary accepted(subset, options, previous);
    require(accepted.publish(sink, overflow, 19), "hidden label affected selected counters");
    require(sink.str().find("\"root\":\"z\"") == std::string::npos, "hidden label exposed");
}

std::string on_poll(const std::string& rows, uint64_t scan) {
    std::istringstream lines(rows);
    std::string line, expected;
    while (std::getline(lines, line)) {
        if (line.find("\"changes\":0,") != std::string::npos) continue;
        const auto position = line.find(",\"root\":");
        require(position != std::string::npos, "bad reference summary");
        line.insert(position, ",\"scan\":" + std::to_string(scan));
        expected += line + "\n";
    }
    return expected;
}

void simulated(unsigned config, uint64_t polls) {
    const Policy policy{{"a", "empty", "z"}, {}, {}};
    Selection view;
    if (config & 1) view.only = {"src/**"};
    if (config & 2) view.omit = {"**/hold"};
    if (config & 4) view.labels = {"a", "empty"};
    const Selector selected(view, policy);
    ReportOptions options;
    options.summary = true;
    options.ignore_mode = (config & 2) != 0;
    if (config & 1) options.events = {"modified", "removed"};
    std::minstd_rand source(0x578u + config);
    Entries current;
    auto edit = [&] {
        auto id = source() % 24;
        Key key{id % 2 ? "a" : "z", std::string(id % 3 ? "src/" : "out/") +
                (id % 5 ? "" : "hold/") + std::to_string(id)};
        switch (source() % 5) {
        case 0: current.erase(key); break;
        case 1: current[key] = {"symlink", 0777, 0, "../target"}; break;
        case 2:
            if (auto it = current.find(key); it != current.end()) it->second.mode ^= 0100;
            break;
        default: current[key] = file(source() % 4096); break;
        }
    };
    for (unsigned i = 0; i < 32; ++i) edit();
    Snapshot previous{policy, current};
    WatchSummary incremental(selected, options, previous.entries);
    using Ms = Debouncer::Delay;
    Debouncer debounce(current, Ms(config % 4), Ms(7));
    for (uint64_t scan = 1; scan <= polls; ++scan) {
        const unsigned edits = static_cast<unsigned>(source() % 8);
        for (unsigned i = 0; i < edits; ++i) edit();
        const auto ready = debounce.observe(current, Debouncer::Time{} + Ms(scan), scan % 23 == 0);
        Snapshot next = previous;
        for (const auto& [key, change] : ready) {
            if (change.after) next.entries[key] = *change.after;
            else next.entries.erase(key);
        }
        std::ostringstream full, compact;
        const bool reference = report(full, previous, next, options, selected);
        const auto events = incremental.publish(compact, ready, scan);
        uint64_t expected = 0;
        for (const auto& [key, change] : ready)
            if (selected.matches(key) && options.accepts(change)) ++expected;
        require(events == expected && (events != 0) == reference, "watch event count mismatch");
        require(compact.str() == on_poll(full.str(), scan), "incremental summary mismatch");
        previous = std::move(next);
    }
}

} // namespace

int main() {
    edges();
    for (unsigned config = 0; config < 8; ++config) simulated(config, 512);
    std::cout << "watch summary: 4096 polls matched full counts, overflow edges passed\n";
}
