#pragma once

#include "delta.hpp"
#include "records.hpp"

namespace pq::wire {

// Header values are provisional until next() reaches verified EOF.
class DeltaReader {
    std::string name_;
    Input input_;
    std::string line_, base_, target_, digest_;
    Key previous_;
    Sha256 hash_;
    uint64_t expected_ = 0, seen_ = 0;
    size_t line_no_ = 1;
    bool complete_ = false;

    void read_header();
    [[noreturn]] void problem(const std::exception&) const;
public:
    explicit DeltaReader(const Manifest& file);
    bool next(Edit& edit);
    void rewind_verified();
    const std::string& base() const { return base_; }
    const std::string& target() const { return target_; }
};

} // namespace pq::wire
