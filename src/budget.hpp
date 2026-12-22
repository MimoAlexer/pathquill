#pragma once

#include "model.hpp"

#include <limits>

namespace pq {

// Runtime limits preserve the capture policy. Exceeding one aborts the
// observation so a partial inventory cannot be mistaken for removals.
struct ScanLimits {
    static constexpr uint64_t unlimited = std::numeric_limits<uint64_t>::max();
    uint64_t entries = unlimited;
    uint64_t bytes = unlimited;
    uint64_t file_bytes = unlimited;
};

class ScanBudget {
    ScanLimits limits_;
    uint64_t used_entries_ = 0, used_bytes_ = 0;
public:
    explicit ScanBudget(ScanLimits limits) : limits_(limits) {}

    void account(const Entry& entry) {
        if (used_entries_ >= limits_.entries)
            throw Error("scan would exceed --limit-entries " + std::to_string(limits_.entries));
        if (entry.kind == "file") {
            if (entry.size > limits_.file_bytes)
                throw Error("scan would exceed --limit-file-bytes " +
                            std::to_string(limits_.file_bytes));
            // Check before adding. A wrapped sum must never look affordable.
            if (entry.size > limits_.bytes - used_bytes_)
                throw Error("scan would exceed --limit-bytes " + std::to_string(limits_.bytes));
            used_bytes_ += entry.size;
        }
        ++used_entries_;
    }
};

} // namespace pq
