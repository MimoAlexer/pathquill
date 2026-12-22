#include "workers.hpp"

#include <chrono>
#include <iostream>
#include <memory>
#include <stdexcept>

using namespace std::chrono_literals;

namespace {
void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}
}

int main() {
    using Stop = const std::atomic<bool>&;
    {
        pq::HashWorkers pool(3);
        std::promise<void> unblock;
        auto gate = unblock.get_future().share();
        auto first = pool.submit([gate](Stop) {
            gate.wait();
            return std::string("first");
        });
        auto next = pool.submit([owned = std::make_unique<int>(42)](Stop) {
            return std::to_string(*owned);
        });
        auto failure = pool.submit([](Stop) -> std::string {
            throw std::runtime_error("worker exception");
        });
        bool concurrent = next.wait_for(5s) == std::future_status::ready;
        unblock.set_value();
        require(concurrent, "second worker made no progress");
        require(next.get() == "42" && first.get() == "first", "result ownership");
        bool propagated = false;
        try { (void)failure.get(); }
        catch (const std::runtime_error& e) { propagated = std::string(e.what()) == "worker exception"; }
        require(propagated, "exception was lost");
        auto recovered = pool.submit([](Stop) { return std::string("ready"); });
        require(recovered.get() == "ready", "worker did not recover");
    }

    // Saturate all 32 workers before releasing a batch. Every task owns a
    // unique object, and a failed result must affect only its own future.
    {
        constexpr unsigned jobs = 32, count = 1024;
        std::atomic<unsigned> entered_count{0};
        std::promise<void> all_entered, unblock;
        auto active = all_entered.get_future();
        auto gate = unblock.get_future().share();
        std::vector<std::future<std::string>> results;
        pq::HashWorkers pool(jobs);
        for (unsigned i = 0; i < count; ++i) {
            results.push_back(pool.submit(
                [token = std::make_unique<unsigned>(i), &entered_count,
                 &all_entered, gate](Stop) {
                    if (*token < jobs) {
                        if (++entered_count == jobs) all_entered.set_value();
                        if (gate.wait_for(10s) != std::future_status::ready)
                            throw std::runtime_error("worker gate timeout");
                    }
                    const auto value = std::to_string(*token);
                    if (*token % 37 == 0) throw std::runtime_error(value);
                    return value;
                }));
        }
        const bool full = active.wait_for(5s) == std::future_status::ready;
        unblock.set_value();
        require(full, "could not occupy every worker");
        for (unsigned i = count; i > 0; --i) {
            const auto index = i - 1;
            bool failed = false;
            std::string result;
            try { result = results[index].get(); }
            catch (const std::runtime_error& e) { failed = true; result = e.what(); }
            require(failed == (index % 37 == 0) && result == std::to_string(index),
                    "parallel task returned the wrong value or exception");
        }
    }

    std::future<std::string> running, queued;
    std::promise<void> entered;
    auto started = entered.get_future();
    {
        pq::HashWorkers pool(1);
        running = pool.submit([&](Stop cancelled) {
            entered.set_value();
            auto end = std::chrono::steady_clock::now() + 5s;
            while (!cancelled && std::chrono::steady_clock::now() < end)
                std::this_thread::sleep_for(1ms);
            return cancelled ? std::string("cancelled") : std::string("timed out");
        });
        require(started.wait_for(5s) == std::future_status::ready, "first task never started");
        queued = pool.submit([](Stop) { return std::string("must not run"); });
    }
    require(running.get() == "cancelled", "active task missed shutdown");
    bool dropped = false;
    try { (void)queued.get(); }
    catch (const std::future_error& e) { dropped = e.code() == std::future_errc::broken_promise; }
    require(dropped, "queued task should have been cancelled");
    std::cout << "workers: concurrency, ownership, exception recovery and shutdown passed\n";
}
