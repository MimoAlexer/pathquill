#pragma once

#include "scan.hpp"
#include "report.hpp"

namespace pq {

struct CompareOptions {
    const Roots& left;
    const Roots& right;
    const Policy& policy;
    const Selection& selection;
    const ReportOptions& report;
    const std::string& output;
    const ScanLimits& limits;
    unsigned jobs;
    size_t chunk_entries;
};

// Compare two sequential local observations. Neither side is a persistent
// baseline. A saved report must be outside both sets of pinned roots.
bool compare_trees(const CompareOptions&, std::ostream& out, std::ostream* metrics);

} // namespace pq
