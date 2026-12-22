#include "model.hpp"

#include <cstdlib>
#include <iostream>
#include <random>

namespace {

using namespace pq;
using namespace std::chrono_literals;

size_t checks = 0;

void require(bool ok, const char* detail) {
    ++checks;
    if (!ok) {
        std::cerr << "failed: " << detail << '\n';
        std::exit(1);
    }
}

const Key a{"tree", "a"}, b{"tree", "b"};
const Entry v1{"file", 0600, 1, "x"}, v2{"file", 0600, 1, "y"};
const Entry dir{"dir", 0755, 0, {}};

void timing() {
    const Debouncer::Time t{};
    Debouncer d({{a, v1}}, 100ms);
    require(d.observe({{a, v2}, {b, v1}}, t).empty(), "first change waits");
    require(d.pending_count() == 2, "both debounce timers active");
    bool refused = false;
    try { (void)std::move(d).release_settled(); }
    catch (const Error&) { refused = true; }
    require(refused, "unsettled state must refuse checkpoint");
    require(d.observe({{a, dir}, {b, v1}}, t + 99ms).empty(), "reset one path");
    auto x = d.observe({{a, dir}, {b, v1}}, t + 100ms);
    require(x.size() == 1 && x.at(b).event() == "added", "other path reaches deadline");
    require(!x.at(b).before && x.at(b).after == v1, "addition payload");
    require(d.observe({{a, dir}}, t + 198ms).empty(), "deletion waits");
    x = d.observe({{a, dir}}, t + 199ms);
    require(x.size() == 1 && x.at(a).event() == "replaced", "type change replaces");
    require(x.at(a).before == v1 && x.at(a).after == dir, "uses last published version");
    require(d.observe({{a, dir}, {b, v1}}, t + 200ms).empty(), "cancel deletion");
    require(d.observe({}, t + 201ms).empty(), "new deletions wait");
    x = d.observe({}, t + 301ms);
    require(x.size() == 2 && x.at(b).event() == "removed", "deletion after quiet period");
    require(d.observe({}, t + 500ms).empty(), "no repeated events");
    require(d.observe({{a, v1}}, t + 600ms).empty(), "short-lived addition waits");
    require(d.observe({}, t + 650ms).empty(), "short-lived addition cancelled");
    require(d.observe({}, t + 900ms).empty(), "cancellation has no later effect");

    require(d.pending_count() == 0, "no timers remain");
    require(std::move(d).release_settled().empty(), "checkpoint matches settled state");

    Debouncer immediate({{a, v1}}, 0ms);
    x = immediate.observe({{a, v2}, {b, v2}}, t);
    require(x.size() == 2 && x.at(a).event() == "modified", "zero debounce");
    require(immediate.observe({{a, v2}, {b, v2}}, t).empty(), "same observation quiet");
}

// Independent history oracle: a value is publishable when its identical
// suffix of observations spans the quiet period, regardless of other keys.
void histories() {
    std::mt19937 random(0x51554c4c);
    using Value = std::optional<Entry>;
    const Value states[] = {std::nullopt, v1, v2, dir};
    std::vector<Key> keys{{"A", "x"}, {"A", "y"}, {"B", "x"}, {"B", "y"}};
    for (int delay : {0, 1, 70, 125, 300}) {
        Debouncer d({}, Debouncer::Delay(delay));
        std::map<Key, std::vector<std::pair<int, Value>>> seen;
        std::map<Key, Value> published;
        int now = 0;
        for (int step = 0; step < 2000; ++step) {
            now += static_cast<int>(random() % 41);
            Entries observed;
            Changes expected;
            for (const auto& key : keys) {
                auto& h = seen[key];
                Value v = h.empty() || random() % 5 == 0 ? states[random() % 4] : h.back().second;
                if (v) observed.emplace(key, *v);
                h.emplace_back(now, v);
                int first = now;
                for (auto it = h.rbegin(); it != h.rend() && it->second == v; ++it)
                    first = it->first;
                if (v != published[key] && now - first >= delay) {
                    expected[key] = {published[key], v};
                    published[key] = v;
                }
            }
            auto result = d.observe(observed, Debouncer::Time{} + Debouncer::Delay(now));
            require(result.size() == expected.size(), "history event count");
            for (const auto& [key, change] : expected) {
                require(result.at(key).before == change.before, "history before");
                require(result.at(key).after == change.after, "history after");
            }
        }
    }
}

} // namespace

int main() {
    timing();
    histories();
    std::cout << "debounce: " << checks << " checks passed across 10000 simulated polls\n";
}
