#include "retry.hpp"

#include <chrono>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using namespace std::chrono_literals;
using Trace = std::vector<std::string>;
using Ms = std::chrono::milliseconds;
size_t checks = 0;
std::string scenario;

void require(bool condition, const char* why) {
    ++checks;
    if (!condition) {
        std::cerr << "retry test failed [" << scenario << "]: " << why << '\n';
        std::exit(1);
    }
}

// Independent schedule oracle. A trace ends at an attempt, including on
// exhaustion. Root checks surround every wait only for an opted-in policy.
Trace schedule(unsigned extra, unsigned attempts) {
    const int early[] = {10, 10, 50, 100, 200, 400};
    Trace result{"A0"};
    for (unsigned i = 0; i + 1 < attempts; ++i) {
        if (extra) result.emplace_back("verify");
        result.emplace_back("wait " + std::to_string(i < 6 ? early[i] : 800));
        if (extra) result.emplace_back("verify");
        result.emplace_back("A" + std::to_string(i + 1));
    }
    return result;
}

enum class Fault { none, fatal, unstable, interrupt };

struct Script {
    Trace calls;

    unsigned run(unsigned extra, unsigned succeed_at, Fault fault = Fault::none,
                 size_t fault_at = 0) {
        const auto record = [&](std::string action) {
            calls.emplace_back(std::move(action));
            if (calls.size() != fault_at + 1) return;
            if (fault == Fault::interrupt) throw pq::Interrupted{};
            if (fault == Fault::fatal) throw pq::Error("hard failure");
            if (fault == Fault::unstable) throw pq::Unstable("root check");
        };
        return pq::retry_scan(extra, [&](unsigned index) {
            record("A" + std::to_string(index));
            if (index < succeed_at) throw pq::Unstable("busy child");
            return 700u + index;
        }, [&] { record("verify"); },
           [&](Ms delay) { record("wait " + std::to_string(delay.count())); });
    }
};

void budgets() {
    for (unsigned extra = 0; extra <= 32; ++extra) {
        const unsigned limit = 3 + extra;
        for (unsigned success = 0; success < limit; ++success) {
            scenario = "extra " + std::to_string(extra) + ", success " + std::to_string(success);
            Script s;
            require(s.run(extra, success) == 700u + success, "successful value");
            require(s.calls == schedule(extra, success + 1), "callback order or backoff");
        }
        scenario = "extra " + std::to_string(extra) + ", exhausted";
        Script s;
        try {
            (void)s.run(extra, limit);
            require(false, "exhaustion accepted");
        } catch (const pq::Unstable&) {
            require(false, "exhaustion escaped as retryable");
        } catch (const pq::Error&) {
            require(s.calls == schedule(extra, limit), "incorrect exhaustion boundary");
        }
    }
    for (unsigned extra : {33u, std::numeric_limits<unsigned>::max()}) {
        scenario = "invalid budget " + std::to_string(extra);
        Script s;
        try {
            (void)s.run(extra, 0);
            require(false, "invalid budget accepted");
        } catch (const std::exception&) {
            require(s.calls.empty(), "invalid budget invoked a callback");
        }
    }
}

void interruptions_and_failures() {
    // Inject at every attempt, before/after each wait and inside the wait.
    // No callbacks may run after the failure, even when retries remain.
    for (unsigned extra : {0u, 1u, 32u}) {
        const auto full = schedule(extra, 3 + extra);
        Trace prefix;
        for (size_t i = 0; i < full.size(); ++i) {
            prefix.push_back(full[i]);
            scenario = "extra " + std::to_string(extra) + ", callback " +
                       std::to_string(i) + " (" + full[i] + ")";
            for (auto fault : {Fault::interrupt, Fault::fatal, Fault::unstable}) {
                if (fault == Fault::unstable && full[i] != "verify") continue;
                Script s;
                try {
                    (void)s.run(extra, 2 + extra, fault, i);
                    require(false, "ignored callback failure");
                } catch (const pq::Interrupted& stop) {
                    require(fault == Fault::interrupt, "unexpected interruption");
                    require(stop.recovering == (extra != 0 && i != 0),
                            "incorrect recovery flag");
                } catch (const pq::Unstable& e) {
                    require(fault == Fault::unstable && std::string(e.what()) == "root check",
                            "root error changed or retried");
                } catch (const pq::Error& e) {
                    require(fault == Fault::fatal && std::string(e.what()) == "hard failure",
                            "fatal callback error changed or retried");
                }
                require(s.calls == prefix, "callbacks continued after failure");
            }
        }
    }
}

void debounce() {
    using pq::Debouncer;
    using pq::Entries;
    const Debouncer::Time t{};
    const pq::Key a{"a", "same"}, b{"b", "same"}, c{"a", "new"};
    const pq::Entry old{"file", 0600, 1, "x"}, edit{"file", 0600, 1, "y"};
    const pq::Entry dir{"dir", 0755, 0, {}};
    const Entries initial{{a, old}, {b, old}};
    const Entries changed{{a, edit}, {c, dir}};

    scenario = "quiet restarts after each gap";
    Debouncer gap(initial, 100ms);
    require(gap.observe(changed, t).empty(), "first poll waits");
    require(gap.observe(changed, t + 500ms, true).empty(), "gap counted as quiet");
    require(gap.pending_count() == 3, "lost an addition, removal or edit");
    require(gap.observe(changed, t + 550ms, true).empty(), "second gap counted as quiet");
    require(gap.observe(changed, t + 649ms).empty(), "quiet settled one ms early");
    const auto settled = gap.observe(changed, t + 650ms, false);
    require(settled.size() == 3 && settled.at(a).before == old && settled.at(a).after == edit &&
            settled.at(b).before == old && !settled.at(b).after &&
            !settled.at(c).before && settled.at(c).after == dir, "incorrect settled changes");
    require(gap.pending_count() == 0, "timers left after settlement");
    require(std::move(gap).release_settled() == changed, "wrong recovered checkpoint");

    scenario = "independent maximum deadlines survive recovery";
    Debouncer capped(initial, 100ms, 150ms);
    require(capped.observe({{a, edit}, {b, old}}, t).empty(), "early edit");
    require(capped.observe({{a, dir}, {b, edit}}, t + 50ms).empty(), "staggered edit");
    require(capped.observe({{a, dir}, {b, edit}}, t + 149ms, true).empty(), "early cap");
    const auto first = capped.observe({{b, edit}}, t + 150ms, true);
    require(first.size() == 1 && first.at(a).before == old && !first.at(a).after,
            "cap must publish latest deletion using original burst time");
    require(capped.pending_count() == 1, "another key inherited the cap");
    require(capped.observe(initial, t + 151ms, true).empty(), "fresh burst and reversion");
    require(capped.pending_count() == 1, "reverted second key remained pending");
    require(capped.observe({{a, edit}, {b, old}}, t + 300ms, true).empty(),
            "forced publication did not reset the cap");
    const auto next = capped.observe(initial, t + 301ms);
    require(next.size() == 1 && !next.at(a).before && next.at(a).after == old,
            "new burst must compare against the published deletion");

    scenario = "overdue reversion cancels both clocks";
    Debouncer reverted(initial, 100ms, 150ms);
    require(reverted.observe(changed, t).empty(), "first changed poll");
    require(reverted.observe(initial, t + 500ms, true).empty(), "published a reverted burst");
    require(reverted.pending_count() == 0, "reversion left timers");
    require(reverted.observe(changed, t + 501ms).empty(), "inherited canceled deadline");
    require(reverted.observe(changed, t + 600ms).empty(), "fresh quiet clock fired early");
    require(reverted.observe(changed, t + 601ms).size() == 3, "normal quiet deadline lost");

    scenario = "immediate mode after recovery";
    Debouncer immediate(initial, 0ms, 150ms);
    require(immediate.observe(changed, t, true).size() == 3, "zero debounce was delayed");
    require(immediate.observe(changed, t, true).empty(), "duplicate publication");
}

} // namespace

int main() {
    budgets();
    interruptions_and_failures();
    debounce();
    std::cout << "retry: " << checks << " checks passed\n";
}
