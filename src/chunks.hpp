#pragma once

#include "scan.hpp"
#include "report.hpp"
#include "fd.hpp"

namespace pq {

// Private runs live beside the requested destination.
void capture_chunks(Scanner& scanner, const Policy& policy, const std::string& output,
                    size_t entries_per_chunk, bool stats, std::ostream& diagnostics);

class Destination;
Fd capture_temporary(Scanner&, const Policy&, const Destination&, size_t entries_per_chunk,
                     std::ostream* metrics);

struct ChunkCheck {
    Manifests steps;
    std::shared_ptr<const Recording> source;
    const std::string& output;
    size_t entries_per_chunk;
    bool delta, stream_steps;
    const ReportOptions& report;
    const Selector& selected;
};

bool check_chunks(Scanner&, wire::SnapshotReader& base, const ChunkCheck&,
                  std::ostream& report, std::ostream* metrics);

} // namespace pq
