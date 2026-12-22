#pragma once

#include "budget.hpp"
#include "report.hpp"

#include <ostream>

namespace pq {

struct WatchOptions {
    unsigned jobs = 1, unstable_retries = 0;
    ScanLimits limits;
    DebounceLimits capacity;
    uint64_t interval = 500;
    uint64_t debounce = 250;
    uint64_t max_delay = 0;
    uint64_t idle = 0;
    uint64_t duration = 0, max_events = 0;
    uint64_t scans = 0;
    bool stats = false, debounce_stats = false;
    bool hash_cache = false, until_change = false, wait_settled = false, save_delta = false;
    uint64_t rehash_every = 60;
    std::string from;
    std::shared_ptr<const Recording> source;
    Strings steps;
    std::string checkpoint, record_steps;
};

// A true result means at least one selected change was emitted.
bool watch(const Roots&, Policy, const WatchOptions&, const Selection&,
           const ReportOptions&, std::ostream& out, std::ostream& err);

} // namespace pq
