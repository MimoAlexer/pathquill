#pragma once

#include "budget.hpp"

#include "interrupt.hpp"
#include <csignal>
#include <ostream>

namespace pq {

inline constexpr unsigned quick_retries = 2;
inline constexpr unsigned max_unstable_retries = 32;

struct RootPin;
struct HashCache;

struct ScanStats {
    uint64_t roots = 0, entries = 0, files = 0, hashed_files = 0, bytes_hashed = 0;
    uint64_t cache_hits = 0, directories = 0, pruned_dirs = 0, excluded = 0;
    uint64_t retries = 0, elapsed_us = 0;
    std::string json(uint64_t scan) const;
    void emit(std::ostream&, uint64_t scan) const;
};

// Snapshot scans may drain completed, sorted batches into private storage.
// An unstable attempt discards every previous batch before starting again.
struct ScanBatches {
    const size_t max_entries;
    explicit ScanBatches(size_t capacity) : max_entries(capacity) {
        if (!capacity) throw Error("empty snapshot chunk size");
    }
    virtual ~ScanBatches() = default;
    virtual void restart() = 0;
    virtual void accept(const Entries&) = 0;
    virtual void finish(uint64_t count) = 0;
};

class Scanner {
    Roots roots_;
    Filters filters_;
    // Keep the identity of the initial root even across independent polls.
    std::map<std::string, std::shared_ptr<RootPin>> pins_;
    std::shared_ptr<HashCache> cache_;
    ScanStats stats_;
    unsigned jobs_;
    ScanLimits limits_;
public:
    Scanner(Roots roots, const Policy& policy, bool hash_cache = false, unsigned jobs = 1,
            ScanLimits limits = {});
    void pin_roots();
    void validate_roots() const;
    Entries scan(bool force_rehash = false, unsigned unstable_retries = 0,
                 ScanBatches* batches = nullptr);
    const ScanStats& stats() const { return stats_; }
    void require_external(int directory) const;
};

} // namespace pq
