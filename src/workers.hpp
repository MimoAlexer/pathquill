#pragma once

#include <atomic>
#include <condition_variable>
#include <deque>
#include <future>
#include <mutex>
#include <stdexcept>
#include <string>
#include <utility>
#include <thread>
#include <vector>

namespace pq {

// The walker owns the submission bound and consumes futures in scan order.
// Each task owns its open file. No worker receives a root, a path to open,
// a directory iterator, or a writable reference into an inventory.
class HashWorkers {
    using Task = std::packaged_task<std::string(const std::atomic<bool>&)>;
    std::mutex mutex_;
    std::condition_variable available_;
    std::deque<Task> tasks_;
    std::atomic<bool> closing_{false};
    std::vector<std::thread> threads_;

    void run() {
        for (;;) {
            Task task;
            {
                std::unique_lock<std::mutex> lock(mutex_);
                available_.wait(lock, [&] { return closing_ || !tasks_.empty(); });
                if (closing_) return;
                task = std::move(tasks_.front());
                tasks_.pop_front();
            }
            // packaged_task forwards exceptions to the scanning thread.
            task(closing_);
        }
    }

    void stop() {
        {
            std::lock_guard<std::mutex> lock(mutex_);
            closing_ = true;
        }
        available_.notify_all();
        for (auto& t : threads_) if (t.joinable()) t.join();
    }

public:
    explicit HashWorkers(unsigned jobs) {
        if (!jobs || jobs > 32) throw std::invalid_argument("invalid worker count");
        threads_.reserve(jobs);
        try {
            for (unsigned i = 0; i < jobs; ++i)
                threads_.emplace_back([this] { run(); });
        } catch (...) {
            stop();
            throw;
        }
    }
    HashWorkers(const HashWorkers&) = delete;
    HashWorkers& operator=(const HashWorkers&) = delete;
    ~HashWorkers() { stop(); }

    template<class Callable>
    std::future<std::string> submit(Callable&& work) {
        Task task(std::forward<Callable>(work));
        auto result = task.get_future();
        {
            std::lock_guard<std::mutex> lock(mutex_);
            tasks_.push_back(std::move(task));
        }
        available_.notify_one();
        return result;
    }
};

} // namespace pq
